"""Names and terms from Settings and participants reach the speech model only (M25)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from stenivo.audio.sources import ArraySource
from stenivo.config import Settings
from stenivo.domain.enums import MeetingStatus, RecordingMode
from stenivo.domain.meeting import MeetingCreate, ParticipantIn
from stenivo.domain.session import StartRequest
from stenivo.llm.base import LLMResult
from stenivo.llm.fake import DemoLLMProvider
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides, Services
from stenivo.transcription.fake import FakeTranscriber
from tests.audio_fakes import FakeBackend, standard_devices
from tests.integration.test_imports import GatedTranscriber, begin, conversation, until_held
from tests.integration.test_session_controller import SPEECH, wait_for
from tests.unit.test_audio_files import wav

Make = Callable[[FakeTranscriber], Awaitable[Services]]
PEOPLE = [ParticipantIn(display_name="Aoife Byrne"), ParticipantIn(display_name="g@example.com")]


class ListeningLLM(DemoLLMProvider):
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def parse[T: BaseModel](
        self,
        *,
        model: str,
        system: str,
        user: str,
        output_type: type[T],
        max_tokens: int,
        context: str = "",
    ) -> LLMResult[T]:
        self.sent += [system, user, context]
        return await super().parse(
            model=model,
            system=system,
            user=user,
            output_type=output_type,
            max_tokens=max_tokens,
            context=context,
        )


@pytest.fixture
def llm() -> ListeningLLM:
    return ListeningLLM()


@pytest.fixture
async def make(settings: Settings, llm: ListeningLLM) -> AsyncIterator[Make]:
    started: list[Services] = []

    async def build(transcriber: FakeTranscriber) -> Services:
        services = await Services.start(
            settings.model_copy(update={"speaker_embedder": "fake"}),
            MemorySecretStore(),
            overrides=Overrides(
                source_factory=lambda kind, device_name: ArraySource(
                    kind, SPEECH, realtime=True, name=device_name
                ),
                transcriber_factory=lambda _user: transcriber,
                llm_factory=lambda _user: llm,
                audio_backend=FakeBackend(devices=standard_devices(), default_index=0),
            ),
        )
        started.append(services)
        return services

    yield build
    for services in started:
        await services.stop()


async def record(svc: Services, transcriber: FakeTranscriber) -> tuple[str, list[str]]:
    """Start a meeting, change the list while it runs, stop; the start's warnings."""
    meeting = await svc.meetings.create(
        MeetingCreate(mode=RecordingMode.VIRTUAL, participants=PEOPLE),
        default_template_id="general",
    )
    snapshot = await svc.sessions.start(meeting.id, StartRequest())
    await svc.settings.update({"terms": ["Later"]})
    await wait_for(lambda: transcriber.interim_flags.count(False) >= 2)
    await svc.sessions.stop(meeting.id)
    done = await svc.sessions.wait_finalized(meeting.id)
    assert done.status is MeetingStatus.COMPLETED
    return meeting.id, [
        w.message for s in snapshot.sources for w in s.warnings if w.code == "terms"
    ]


async def test_a_recording_uses_participants_then_the_list_it_started_with(
    make: Make, llm: ListeningLLM, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="stenivo")
    transcriber = FakeTranscriber()
    svc = await make(transcriber)
    await svc.settings.update({"terms": ["Quorvia", "Zentrix"]})
    _, warnings = await record(svc, transcriber)

    # Live and final lines alike; the address and the later change are not used.
    assert set(transcriber.terms) == {("Aoife Byrne", "Quorvia", "Zentrix")}
    assert warnings == []
    assert llm.sent
    logged = " ".join(f"{r.getMessage()} {vars(r)}" for r in caplog.records)
    assert "Names and terms chosen" in logged
    for word in ("Quorvia", "Zentrix"):
        assert not any(word in text for text in llm.sent)
        assert word not in logged
    assert "Aoife" not in logged


async def test_a_recording_says_when_terms_do_not_fit(make: Make) -> None:
    transcriber = FakeTranscriber(term_room=1)
    svc = await make(transcriber)
    await svc.settings.update({"terms": ["Quorvia", "Zentrix"]})
    _, warnings = await record(svc, transcriber)
    assert set(transcriber.terms) == {("Aoife Byrne",)}
    assert len(warnings) == 1
    assert warnings[0].startswith("2 of 3 names and terms didn't fit")


async def test_an_import_uses_them_also_after_a_restart(make: Make, tmp_path: Path) -> None:
    first = GatedTranscriber(2)
    svc = await make(first)
    await svc.settings.update({"terms": ["Quorvia"]})
    meeting_id = await begin(
        svc, wav(tmp_path / "a.wav", conversation(4)), participants=[p.model_dump() for p in PEOPLE]
    )
    await until_held(first)
    first.release.set()
    await svc.stop()

    second = FakeTranscriber(term_room=1)
    again = await make(second)
    await again.imports.wait()
    await again.sessions.wait_finalized(meeting_id)
    assert set(first.terms) == {("Aoife Byrne", "Quorvia")}
    assert set(second.terms) == {("Aoife Byrne",)}


async def test_an_import_says_when_terms_do_not_fit(make: Make, tmp_path: Path) -> None:
    gate = GatedTranscriber(1)
    gate.fit_terms = lambda terms: []  # type: ignore[method-assign]
    svc = await make(gate)
    await svc.settings.update({"terms": ["Quorvia"]})
    await begin(svc, wav(tmp_path / "a.wav", conversation(2)))
    await until_held(gate)
    active = svc.imports.active()
    assert active is not None
    assert "1 of 1 names and terms didn't fit" in (active.progress.message or "")
    gate.release.set()
    await svc.imports.wait()


async def test_settings_api(client: httpx.AsyncClient, auth: dict[str, str]) -> None:
    async def patch(terms: Any) -> httpx.Response:
        return await client.patch("/api/settings", json={"terms": terms}, headers=auth)

    saved = await patch([" Quorvia ", "", "quorvia"])
    assert saved.json()["values"]["terms"] == ["Quorvia"]
    too_many = await patch([f"t{i}" for i in range(41)])
    assert too_many.status_code == 422
    assert "at most 40" in too_many.json()["detail"]
    assert (await patch(["x" * 61])).status_code == 422
    assert (await patch("Quorvia")).status_code == 422
    kept = await client.get("/api/settings", headers=auth)
    assert kept.json()["values"]["terms"] == ["Quorvia"]
    assert (await patch(None)).json()["values"]["terms"] == []
