"""Local models through Ollama (M22) against a real database and a scripted Ollama.

The scripted server stands in for Ollama on loopback: it answers by the JSON
schema each request asks for, and records every request so the tests can
check nothing went anywhere else and no cloud provider was used.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import httpx2
import pytest
from sqlalchemy import select

from stenivo.app import create_app
from stenivo.config import Settings
from stenivo.domain.enums import MeetingStatus
from stenivo.domain.meeting import MeetingCreate
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides, Services
from stenivo.storage import models as m

LINES = [
    ("Others", "Let's ship the beta on Friday."),
    ("Me", "Agreed, Friday it is."),
]
ANSWERS: dict[str, dict[str, Any]] = {
    "NotesDelta": {"rolling_summary": "Beta ships Friday.", "add": []},
    "FinalNotes": {"executive_summary": "The team agreed to ship the beta on Friday."},
}


class FakeOllama:
    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.down = False

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if self.down:
            raise httpx2.ConnectError("connection refused")
        if request.url.path == "/api/tags":
            return httpx2.Response(
                200,
                json={"models": [{"name": "qwen3:8b", "size": 5, "details": {}}]},
            )
        body = json.loads(request.content)
        answer = ANSWERS[body["format"]["title"]]
        return httpx2.Response(
            200,
            json={
                "message": {"role": "assistant", "content": json.dumps(answer)},
                "done_reason": "stop",
                "prompt_eval_count": 50,
                "eval_count": 10,
            },
        )

    def chat_models(self) -> list[str]:
        return [json.loads(r.content)["model"] for r in self.requests if r.url.path == "/api/chat"]


@pytest.fixture
def ollama() -> FakeOllama:
    return FakeOllama()


@pytest.fixture
async def svc(settings: Settings, ollama: FakeOllama) -> AsyncIterator[Services]:
    services = await Services.start(
        settings,
        MemorySecretStore(),
        overrides=Overrides(ollama_transport=httpx2.MockTransport(ollama)),
    )
    await services.settings.update(
        {
            "llm_provider": "ollama",
            "ollama_incremental_model": "llama3.2",
            "ollama_final_model": "qwen3:8b",
        }
    )
    yield services
    await services.stop()


async def stopped_meeting(svc: Services) -> str:
    detail = await svc.meetings.create(MeetingCreate(), default_template_id="general")
    for index, (speaker, text) in enumerate(LINES):
        await svc.transcripts.add_segment(
            detail.id,
            source="mic" if speaker == "Me" else "system",
            speaker_label=speaker,
            start_ms=index * 5000,
            end_ms=index * 5000 + 4000,
            text=text,
            provider="fake",
        )
    await svc.session_store.transition(detail.id, "start")
    await svc.session_store.transition(detail.id, "stop")
    return detail.id


async def test_a_meeting_is_written_by_the_local_model(svc: Services, ollama: FakeOllama) -> None:
    mid = await stopped_meeting(svc)
    svc.sessions._launch_finalize(mid)  # pyright: ignore[reportPrivateUsage]
    snap = await svc.sessions.wait_finalized(mid)

    assert snap.status is MeetingStatus.COMPLETED
    view = await svc.notes.view(mid)
    assert view.final_summary is not None
    # Live notes use the live model, the summary uses the summary model.
    assert ollama.chat_models() == ["llama3.2", "qwen3:8b"]
    assert {(r.url.host, r.url.port) for r in ollama.requests} == {("127.0.0.1", 11434)}

    detail = await svc.meetings.get(mid)
    assert detail.llm_provider == "ollama"
    assert not detail.used_external_processing  # nothing left this Mac
    async with svc.db.session() as session:
        calls = (await session.scalars(select(m.LlmCall).where(m.LlmCall.meeting_id == mid))).all()
    assert {c.model for c in calls} == {"llama3.2", "qwen3:8b"}
    assert all(c.input_tokens == 50 for c in calls)


async def test_ollama_down_never_falls_back_to_the_cloud(svc: Services, ollama: FakeOllama) -> None:
    # An Anthropic key is present, yet nothing may be sent to Anthropic
    # (the conftest makes any Anthropic client fail the test).
    svc.credentials.set("anthropic", "sk-ant-test-key-0123456789")
    ollama.down = True
    mid = await stopped_meeting(svc)
    svc.sessions._launch_finalize(mid)  # pyright: ignore[reportPrivateUsage]
    snap = await svc.sessions.wait_finalized(mid)

    assert snap.status is MeetingStatus.NEEDS_ATTENTION
    assert snap.attention is not None
    assert "Ollama isn't running" in snap.attention
    assert (await svc.meetings.get(mid)).counts.transcript_segments == len(LINES)
    assert not (await svc.meetings.get(mid)).used_external_processing


async def test_no_local_model_chosen_explains_itself(svc: Services, ollama: FakeOllama) -> None:
    await svc.settings.update({"ollama_incremental_model": "", "ollama_final_model": ""})
    mid = await stopped_meeting(svc)
    svc.sessions._launch_finalize(mid)  # pyright: ignore[reportPrivateUsage]
    snap = await svc.sessions.wait_finalized(mid)
    assert snap.status is MeetingStatus.NEEDS_ATTENTION
    assert snap.attention is not None
    assert "Choose a local model" in snap.attention
    assert ollama.requests == []


async def test_settings_refuse_a_remote_ollama(svc: Services) -> None:
    with pytest.raises(ValueError, match="this Mac"):
        await svc.settings.update({"ollama_url": "http://10.0.0.5:11434"})
    assert (await svc.settings.get()).values.ollama_url == "http://127.0.0.1:11434"


# ------------------------------------------------------------------- API


@pytest.fixture
def api(settings: Settings, ollama: FakeOllama) -> Callable[[], Any]:
    def make() -> Any:
        app = create_app(
            settings,
            secret_store=MemorySecretStore(),
            overrides=Overrides(ollama_transport=httpx2.MockTransport(ollama)),
        )
        return app

    return make


async def test_models_endpoint(
    api: Callable[[], Any], ollama: FakeOllama, auth: dict[str, str]
) -> None:
    app = api()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
        ) as http,
    ):
        assert (await http.get("/api/llm/ollama/models")).status_code == 401
        body = (await http.get("/api/llm/ollama/models", headers=auth)).json()
        assert body == {
            "url": "http://127.0.0.1:11434",
            "reachable": True,
            "models": [{"name": "qwen3:8b", "size_bytes": 5, "parameter_size": None}],
            "error": None,
        }

        ollama.down = True
        body = (await http.get("/api/llm/ollama/models", headers=auth)).json()
        assert body["reachable"] is False
        assert body["models"] == []
        assert "isn't running" in body["error"]

        bad = await http.patch(
            "/api/settings", headers=auth, json={"ollama_url": "http://example.com:11434"}
        )
        assert bad.status_code == 422

        ok = await http.patch("/api/settings", headers=auth, json={"llm_provider": "ollama"})
        assert ok.status_code == 200
        info = (await http.get("/api/info", headers=auth)).json()
        assert info["processing"]["llm_provider"] == "ollama"
        assert info["processing"]["llm_is_local"] is True
