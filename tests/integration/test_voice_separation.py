"""In-person voice separation through the session controller, storage and API (M9)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import httpx
import numpy as np
import pytest
from sqlalchemy import select

from stenivo.audio.sources import ArraySource, Source
from stenivo.config import Settings
from stenivo.domain.enums import AudioSource, RecordingMode
from stenivo.domain.meeting import MeetingCreate, ParticipantIn, SpeakerAssignmentIn
from stenivo.domain.session import StartRequest
from stenivo.llm.fake import DemoLLMProvider
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides, Services
from stenivo.session.controller import NO_VOICE_MODEL
from stenivo.storage import models as m
from stenivo.transcription.fake import FakeTranscriber
from tests.audio_fakes import FakeBackend, silence, standard_devices
from tests.integration.test_api_export import services_of
from tests.integration.test_session_controller import new_meeting

Auth = dict[str, str]


def voice(hz: float, seconds: float) -> np.ndarray:
    t = np.arange(round(seconds * 16_000)) / 16_000
    return (0.2 * np.sin(2 * np.pi * hz * t)).astype(np.float32)


# Two "people" (pitches) taking turns; the gaps end lines (1.5 s > 1.2 s).
CONVERSATION = np.concatenate(
    [
        silence(0.3),
        voice(200, 3.0),
        silence(1.5),
        voice(600, 3.0),
        silence(1.5),
        voice(200, 3.0),
        silence(1.5),
    ]
)


def fast_replay(kind: AudioSource, device_name: str) -> Source:
    """Faster than real time: the whole conversation lands in well under a second."""
    return ArraySource(kind, CONVERSATION, name=device_name)


@pytest.fixture
def start_services(settings: Settings) -> Callable[..., Any]:
    started: list[Services] = []

    async def make(**env: Any) -> Services:
        services = await Services.start(
            settings.model_copy(update=env),
            MemorySecretStore(),
            overrides=Overrides(
                source_factory=fast_replay,
                transcriber_factory=lambda _user: FakeTranscriber(),
                llm_factory=lambda _user: DemoLLMProvider(),
                audio_backend=FakeBackend(devices=standard_devices(), default_index=0),
            ),
        )
        started.append(services)
        return services

    return make


async def record(svc: Services, request: StartRequest | None = None) -> tuple[str, list[str]]:
    meeting_id = await new_meeting(svc, RecordingMode.IN_PERSON)
    snapshot = await svc.sessions.start(meeting_id, request or StartRequest())

    async def labels() -> list[str]:
        async with svc.db.session() as session:
            rows = await session.scalars(
                select(m.TranscriptSegment.speaker_label)
                .where(m.TranscriptSegment.meeting_id == meeting_id)
                .order_by(m.TranscriptSegment.start_ms)
            )
            return list(rows)

    for _ in range(200):
        if len(await labels()) >= 3:
            break
        await asyncio.sleep(0.05)
    else:
        raise AssertionError("three lines not transcribed in time")
    warnings = [w.code for s in snapshot.sources for w in s.warnings]
    await svc.sessions.stop(meeting_id)
    await svc.sessions.wait_finalized(meeting_id)
    return meeting_id, [*await labels(), *[f"warning:{w}" for w in warnings]]


async def test_in_person_voices_get_their_own_labels(start_services: Callable[..., Any]) -> None:
    svc = await start_services(speaker_embedder="fake")
    try:
        meeting_id, labels = await record(svc)
        assert labels == ["Speaker 1", "Speaker 2", "Speaker 1"]
        speakers = await svc.meetings.speakers(meeting_id)
        assert [s.speaker_label for s in speakers] == ["Speaker 1", "Speaker 2"]
    finally:
        await svc.stop()


async def test_without_the_voice_model_lines_stay_unlabelled_with_a_notice(
    start_services: Callable[..., Any],
) -> None:
    svc = await start_services()  # local embedder, nothing downloaded
    try:
        _, labels = await record(svc)
        assert labels == ["Speaker", "Speaker", "Speaker", "warning:voices"]
    finally:
        await svc.stop()


async def test_voice_separation_can_be_turned_off(start_services: Callable[..., Any]) -> None:
    svc = await start_services(speaker_embedder="fake")
    try:
        await svc.settings.update({"voice_separation": False})
        _, labels = await record(svc)
        assert labels == ["Speaker", "Speaker", "Speaker"]
    finally:
        await svc.stop()


def test_the_notice_says_where_to_get_the_model() -> None:
    assert "Settings > Transcription" in NO_VOICE_MODEL


# ------------------------------------------------------------ storage / API


async def seeded(svc: Services) -> str:
    detail = await svc.meetings.create(
        MeetingCreate(
            mode=RecordingMode.IN_PERSON,
            participants=[ParticipantIn(display_name="Ana"), ParticipantIn(display_name="Bo")],
        ),
        default_template_id="general",
    )
    for start, label in [(0, "Speaker 2"), (1000, "Speaker 10"), (2000, "Speaker 2")]:
        await svc.transcripts.add_segment(
            detail.id,
            source="mic",
            speaker_label=label,
            start_ms=start,
            end_ms=start + 900,
            text="hello",
            provider="fake",
        )
    return detail.id


async def test_relabel_applies_changes_and_clears_stale_matches(services: Services) -> None:
    meeting_id = await seeded(services)
    ana = (await services.meetings.get(meeting_id)).participants[0].id
    await services.meetings.set_speakers(
        meeting_id,
        [SpeakerAssignmentIn(source="mic", speaker_label="Speaker 2", participant_id=ana)],
    )
    page = await services.meetings.transcript(meeting_id, after_id=0, limit=100)
    ids = [s.id for s in page.items]
    assert await services.transcripts.relabel(meeting_id, "mic", {ids[0]: "Speaker 2"}) == 0
    assert (await services.meetings.speakers(meeting_id))[0].participant_id == ana  # untouched
    assert await services.transcripts.relabel(meeting_id, "mic", {ids[1]: "Speaker 2"}) == 1
    speakers = await services.meetings.speakers(meeting_id)
    assert [(s.speaker_label, s.segments, s.participant_id) for s in speakers] == [
        ("Speaker 2", 3, None)
    ]


async def test_speakers_are_listed_in_order_of_first_appearance(services: Services) -> None:
    meeting_id = await seeded(services)
    labels = [s.speaker_label for s in await services.meetings.speakers(meeting_id)]
    assert labels == ["Speaker 2", "Speaker 10"]


async def test_merge_speakers_over_the_api(client: httpx.AsyncClient, auth: Auth) -> None:
    svc = services_of(client)
    meeting_id = await seeded(svc)
    bo = (await svc.meetings.get(meeting_id)).participants[1].id
    url = f"/api/meetings/{meeting_id}/speakers"
    await client.put(
        url,
        headers=auth,
        json={
            "assignments": [{"source": "mic", "speaker_label": "Speaker 10", "participant_id": bo}]
        },
    )
    merged = await client.post(
        f"{url}/merge",
        headers=auth,
        json={"source": "mic", "from_label": "Speaker 10", "into_label": "Speaker 2"},
    )
    assert merged.status_code == 200
    assert [(s["speaker_label"], s["segments"], s["participant_id"]) for s in merged.json()] == [
        ("Speaker 2", 3, bo)  # the match carried over
    ]
    transcript = (await client.get(f"/api/meetings/{meeting_id}/transcript", headers=auth)).json()
    assert {line["speaker_name"] for line in transcript["items"]} == {"Bo"}

    again = await client.post(
        f"{url}/merge",
        headers=auth,
        json={"source": "mic", "from_label": "Speaker 10", "into_label": "Speaker 2"},
    )
    assert again.status_code == 422
    same = await client.post(
        f"{url}/merge",
        headers=auth,
        json={"source": "mic", "from_label": "Speaker 2", "into_label": "Speaker 2"},
    )
    assert same.status_code == 422


async def test_voice_model_status_route(client: httpx.AsyncClient, auth: Auth) -> None:
    status = (await client.get("/api/transcription/voices", headers=auth)).json()
    assert status["provider"] == "sherpa-onnx"
    assert status["state"] == "missing"
