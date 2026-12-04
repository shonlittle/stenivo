"""Notes endpoints, live notes events, and notes during a real recording."""

from __future__ import annotations

import functools
import time
from collections.abc import Iterator
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from stenivo.app import create_app
from stenivo.audio.sources import ArraySource, Source
from stenivo.config import Settings
from stenivo.domain.enums import AudioSource, NoteKind
from stenivo.llm.fake import ScriptedLLMProvider
from stenivo.notes.schemas import FinalNotes, NewItem, NotesDelta
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides, Services
from stenivo.transcription.fake import FakeTranscriber
from tests.audio_fakes import FakeBackend, silence, standard_devices, tone
from tests.conftest import TEST_TOKEN
from tests.session_helpers import wait_until_done

AUDIO = np.concatenate([tone(1.0), silence(1.5), tone(1.0), silence(1.5)])


def source(kind: AudioSource, device_name: str) -> Source:
    return ArraySource(kind, AUDIO, realtime=True, name=device_name)


def cite_everything(system: str, user: str) -> NotesDelta | FinalNotes:
    import re

    ids = [int(x) for x in re.findall(r"\[seg:(\d+) ", user)]
    if "The meeting has ended" in system:
        return FinalNotes(executive_summary="We talked.")
    return NotesDelta(
        rolling_summary="Talked.",
        add=[NewItem(kind=NoteKind.DISCUSSION_POINT, text="Something was discussed", evidence=ids)],
    )


@pytest.fixture
def llm() -> ScriptedLLMProvider:
    return ScriptedLLMProvider()


@pytest.fixture
def api(settings: Settings, llm: ScriptedLLMProvider) -> Iterator[TestClient]:
    app = create_app(
        settings,
        overrides=Overrides(
            secret_store=MemorySecretStore(),
            audio_backend=FakeBackend(devices=standard_devices(), default_index=0),
            source_factory=source,
            transcriber_factory=lambda _u: FakeTranscriber(),
            llm_factory=lambda _u: llm,
            notes_poll_seconds=0.02,
        ),
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        client.headers["Authorization"] = f"Bearer {TEST_TOKEN}"
        yield client


def services_of(api: TestClient) -> Services:
    return api.app.state.services  # type: ignore[attr-defined, no-any-return]


def new_meeting(api: TestClient) -> str:
    return str(api.post("/api/meetings", json={"mode": "in_person"}).json()["id"])


def wait(predicate: Any, limit: float = 8.0) -> None:
    deadline = time.monotonic() + limit
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        time.sleep(0.05)


def test_notes_crud_locks_and_tombstones(api: TestClient) -> None:
    mid = new_meeting(api)
    empty = api.get(f"/api/meetings/{mid}/notes").json()
    assert empty["items"] == []
    assert empty["status"]["state"] == "idle"

    created = api.post(
        f"/api/meetings/{mid}/notes",
        json={"kind": "action_item", "text": " Book the room ", "owner": "Ana"},
    )
    assert created.status_code == 201
    note = created.json()
    assert (note["text"], note["origin"], note["locked"], note["status"]) == (
        "Book the room",
        "user",
        True,
        "open",
    )

    patched = api.patch(
        f"/api/meetings/{mid}/notes/{note['id']}", json={"status": "done", "owner": ""}
    ).json()
    assert (patched["status"], patched["owner"], patched["revision"]) == ("done", None, 2)

    assert api.delete(f"/api/meetings/{mid}/notes/{note['id']}").status_code == 204
    assert api.get(f"/api/meetings/{mid}/notes").json()["items"] == []
    assert (
        api.patch(f"/api/meetings/{mid}/notes/{note['id']}", json={"text": "x"}).status_code == 404
    )


def test_validation_and_unknown_meetings(api: TestClient) -> None:
    mid = new_meeting(api)
    assert api.get("/api/meetings/nope/notes").status_code == 404
    assert api.post("/api/meetings/nope/notes/refresh").status_code == 404
    bad = api.post(f"/api/meetings/{mid}/notes", json={"kind": "decision", "text": ""})
    assert bad.status_code == 422
    extra = api.post(
        f"/api/meetings/{mid}/notes", json={"kind": "decision", "text": "x", "locked": False}
    )
    assert extra.status_code == 422


def test_notes_need_the_token(settings: Settings, llm: ScriptedLLMProvider) -> None:
    app = create_app(settings, overrides=Overrides(secret_store=MemorySecretStore()))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get("/api/meetings/x/notes").status_code == 401


def test_recording_produces_notes_and_stop_flushes(
    api: TestClient, llm: ScriptedLLMProvider
) -> None:
    llm.push(*[cite_everything] * 6)
    mid = new_meeting(api)
    with api.websocket_connect(
        f"ws://127.0.0.1/api/meetings/{mid}/events", subprotocols=["stenivo", TEST_TOKEN]
    ) as ws:
        assert ws.receive_json()["type"] == "hello"
        assert api.post(f"/api/meetings/{mid}/session/start", json={}).status_code == 200
        types: list[str] = []
        while "transcript.final" not in types:
            types.append(ws.receive_json()["type"])
        refresh = api.post(f"/api/meetings/{mid}/notes/refresh")
        assert refresh.status_code == 202
        event: dict[str, Any] = {}
        while event.get("type") != "notes.updated":
            event = ws.receive_json()
        assert event["notes"]["items"][0]["text"] == "Something was discussed"
        assert event["notes"]["items"][0]["evidence"]

    stopped = api.post(f"/api/meetings/{mid}/session/stop").json()
    assert stopped["status"] == "finalizing"
    assert wait_until_done(api, mid)["status"] == "completed"
    view = api.get(f"/api/meetings/{mid}/notes").json()
    assert view["final_summary"]["text"] == "We talked."
    transcript = api.get(f"/api/meetings/{mid}/transcript").json()["items"]
    covered = {e for item in view["items"] for e in item["evidence"]}
    assert covered == {s["id"] for s in transcript}  # the flush processed the rest
    assert view["usage"]["calls"] == len(llm.requests) >= 1
    assert not services_of(api).notes.is_running(mid)


def test_refresh_without_a_key_reports_disabled(settings: Settings) -> None:
    app = create_app(settings, overrides=Overrides(secret_store=MemorySecretStore()))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        client.headers["Authorization"] = f"Bearer {TEST_TOKEN}"
        mid = str(client.post("/api/meetings", json={}).json()["id"])
        add = functools.partial(
            services_of(client).transcripts.add_segment,
            mid,
            source="mic",
            speaker_label="Me",
            start_ms=0,
            end_ms=1000,
            text="hello",
            provider="fake",
        )
        assert client.portal is not None
        client.portal.call(add)
        assert client.post(f"/api/meetings/{mid}/notes/refresh").status_code == 202

        def status() -> dict[str, Any]:
            return client.get(f"/api/meetings/{mid}/notes").json()["status"]  # type: ignore[no-any-return]

        wait(lambda: status()["state"] == "disabled")
        assert "API key" in status()["message"]
