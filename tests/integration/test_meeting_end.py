"""Asking whether a meeting has ended, and stopping when nobody answers (M17)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from stenivo.app import create_app
from stenivo.audio.sources import ArraySource, Source
from stenivo.config import Settings
from stenivo.domain.enums import AudioSource, MeetingStatus
from stenivo.domain.meeting import MeetingCreate
from stenivo.domain.session import StartRequest
from stenivo.llm.fake import DemoLLMProvider
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides, Services
from stenivo.session.controller import SessionError
from stenivo.transcription.base import TranscriptFinal
from stenivo.transcription.fake import FakeTranscriber
from tests.audio_fakes import FakeBackend, silence, standard_devices
from tests.conftest import TEST_TOKEN


class FakeNotifier:
    def __init__(self) -> None:
        self.asked = 0

    def meeting_may_have_ended(self) -> None:
        self.asked += 1

    def meeting_starting(self) -> None:
        pass


def quiet(kind: AudioSource, device_name: str) -> Source:
    """No speech at all: only the lines a test feeds in are heard."""
    return ArraySource(kind, silence(60), realtime=True, name=device_name)


@pytest.fixture
def notifier() -> FakeNotifier:
    return FakeNotifier()


@pytest.fixture
def make_services(settings: Settings, notifier: FakeNotifier) -> Callable[..., Any]:
    started: list[Services] = []

    async def make(env: Settings = settings) -> Services:
        services = await Services.start(
            env,
            MemorySecretStore(),
            overrides=Overrides(
                source_factory=quiet,
                transcriber_factory=lambda _user: FakeTranscriber(),
                llm_factory=lambda _user: DemoLLMProvider(),
                audio_backend=FakeBackend(devices=standard_devices(), default_index=0),
                notifier=notifier,
            ),
        )
        started.append(services)
        return services

    return make


@pytest.fixture
async def svc(make_services: Callable[..., Any]) -> AsyncIterator[Services]:
    services = await make_services()
    yield services
    await services.stop()


async def recording(services: Services) -> str:
    detail = await services.meetings.create(MeetingCreate(), default_template_id="general")
    await services.sessions.start(detail.id, StartRequest())
    return detail.id


def say(services: Services, meeting_id: str, text: str, end_s: float, segment_id: int = 1) -> None:
    """A final transcript line, as the transcription service publishes it."""
    services.sessions._on_transcript_event(  # pyright: ignore[reportPrivateUsage]
        meeting_id,
        TranscriptFinal(
            segment_id=segment_id,
            source="system",
            speaker_label="Others",
            start_ms=round(end_s * 1000) - 1500,
            end_ms=round(end_s * 1000),
            text=text,
        ),
    )


def drain(services: Services, meeting_id: str) -> Callable[[], list[dict[str, Any]]]:
    sub = services.hub.subscribe(meeting_id)

    def events() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        while not sub.queue.empty():
            event = sub.queue.get_nowait()
            if event["type"] == "session.end_check":
                out.append(event)
        return out

    return events


async def wait_status(services: Services, meeting_id: str, limit_s: float = 10.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + limit_s
    while services.sessions.active_meeting_id == meeting_id:
        if loop.time() > deadline:
            raise AssertionError("still recording")
        await asyncio.sleep(0.05)


async def test_a_farewell_asks_then_stops_when_nobody_answers(
    svc: Services, notifier: FakeNotifier
) -> None:
    meeting_id = await recording(svc)
    events = drain(svc, meeting_id)
    say(svc, meeting_id, "Thanks everyone, bye!", 100)

    await svc.sessions.check_end(meeting_id, now=159)
    assert events() == []
    await svc.sessions.check_end(meeting_id, now=160)
    [asked] = events()
    assert asked["active"] is True
    assert asked["check"] == {"reason": "farewell", "seconds_left": 120.0, "silent_seconds": 60.0}
    assert notifier.asked == 1
    snapshot = await svc.sessions.snapshot(meeting_id)
    assert snapshot.end_detection
    assert snapshot.end_check is not None
    assert snapshot.end_check.reason == "farewell"

    await svc.sessions.check_end(meeting_id, now=279)
    assert svc.sessions.active_meeting_id == meeting_id
    await svc.sessions.check_end(meeting_id, now=280)
    await wait_status(svc, meeting_id)
    done = await svc.sessions.wait_finalized(meeting_id)
    assert done.status is MeetingStatus.COMPLETED
    detail = await svc.meetings.get(meeting_id)
    assert detail.stop_reason == "auto"
    assert detail.last_speech_at is not None
    assert notifier.asked == 1


async def test_ten_minutes_of_silence_asks(svc: Services) -> None:
    meeting_id = await recording(svc)
    events = drain(svc, meeting_id)
    say(svc, meeting_id, "Let's look at the numbers", 30)
    await svc.sessions.check_end(meeting_id, now=629)
    assert events() == []
    await svc.sessions.check_end(meeting_id, now=630)
    [asked] = events()
    assert asked["check"]["reason"] == "silence"


async def test_speaking_during_the_countdown_cancels_it(svc: Services) -> None:
    meeting_id = await recording(svc)
    events = drain(svc, meeting_id)
    say(svc, meeting_id, "bye", 10)
    await svc.sessions.check_end(meeting_id, now=70)
    assert events()[0]["active"] is True

    say(svc, meeting_id, "Actually, one more thing", 80, segment_id=2)
    [cancelled] = events()
    assert cancelled["active"] is False
    assert cancelled["check"] is None
    await svc.sessions.check_end(meeting_id, now=500)  # past the old deadline
    assert svc.sessions.active_meeting_id == meeting_id
    assert (await svc.sessions.snapshot(meeting_id)).end_check is None


async def test_keep_recording_asks_again_only_after_new_speech(svc: Services) -> None:
    meeting_id = await recording(svc)
    events = drain(svc, meeting_id)
    say(svc, meeting_id, "Have a good one", 10)
    await svc.sessions.check_end(meeting_id, now=70)
    events()

    kept = await svc.sessions.keep(meeting_id)
    assert kept.end_check is None
    assert kept.end_detection
    assert [e["active"] for e in events()] == [False]
    await svc.sessions.check_end(meeting_id, now=5000)
    assert events() == []

    say(svc, meeting_id, "Are we still on?", 5000, segment_id=2)
    await svc.sessions.check_end(meeting_id, now=5599)
    assert events() == []
    await svc.sessions.check_end(meeting_id, now=5600)
    assert events()[0]["check"]["reason"] == "silence"


async def test_dont_ask_in_this_meeting(svc: Services, notifier: FakeNotifier) -> None:
    meeting_id = await recording(svc)
    say(svc, meeting_id, "bye", 10)
    await svc.sessions.check_end(meeting_id, now=70)
    kept = await svc.sessions.keep(meeting_id, stop_asking=True)
    assert not kept.end_detection
    say(svc, meeting_id, "more talk", 100, segment_id=2)
    await svc.sessions.check_end(meeting_id, now=10_000)
    assert (await svc.sessions.snapshot(meeting_id)).end_check is None
    assert notifier.asked == 1


async def test_turned_off_in_settings_never_asks(svc: Services, notifier: FakeNotifier) -> None:
    await svc.settings.update({"end_detection": False})
    meeting_id = await recording(svc)
    assert not (await svc.sessions.snapshot(meeting_id)).end_detection
    await svc.sessions.check_end(meeting_id, now=10_000)
    assert notifier.asked == 0


async def test_the_settings_set_the_waits(svc: Services) -> None:
    await svc.settings.update({"end_silence_minutes": 5, "end_countdown_minutes": 1})
    meeting_id = await recording(svc)
    events = drain(svc, meeting_id)
    # Nobody spoke: the silence counts from the start (a moment after 0 s).
    await svc.sessions.check_end(meeting_id, now=298)
    assert events() == []
    await svc.sessions.check_end(meeting_id, now=301)
    assert events()[0]["check"]["seconds_left"] == 60.0


async def test_pausing_withdraws_the_question_and_a_paused_meeting_is_not_asked(
    svc: Services, notifier: FakeNotifier
) -> None:
    meeting_id = await recording(svc)
    events = drain(svc, meeting_id)
    say(svc, meeting_id, "bye", 10)
    await svc.sessions.check_end(meeting_id, now=70)
    events()
    paused = await svc.sessions.pause(meeting_id)
    assert paused.end_check is None
    assert [e["active"] for e in events()] == [False]
    await svc.sessions.check_end(meeting_id, now=10_000)
    assert events() == []
    assert svc.sessions.active_meeting_id == meeting_id
    assert notifier.asked == 1


async def test_a_user_stop_is_recorded_as_such(svc: Services) -> None:
    meeting_id = await recording(svc)
    say(svc, meeting_id, "Hello", 2)
    await svc.sessions.stop(meeting_id)
    await svc.sessions.wait_finalized(meeting_id)
    detail = await svc.meetings.get(meeting_id)
    assert detail.stop_reason == "user"
    assert detail.last_speech_at is not None


async def test_an_automatic_stop_after_the_question_was_answered_does_nothing(
    svc: Services,
) -> None:
    meeting_id = await recording(svc)
    snapshot = await svc.sessions.stop(meeting_id, auto=True)  # no open question
    assert snapshot.status is MeetingStatus.RECORDING
    assert svc.sessions.active_meeting_id == meeting_id
    with pytest.raises(SessionError):
        await svc.sessions.keep("someone-else")


async def test_the_watch_runs_by_itself_with_short_timings(
    make_services: Callable[..., Any], settings: Settings, notifier: FakeNotifier
) -> None:
    """The real timer, with every wait shortened (as the end-to-end test does)."""
    fast = settings.model_copy(update={"end_timing_scale": 0.002})
    services: Services = await make_services(fast)
    try:
        meeting_id = await recording(services)  # 1.2 s of silence, 0.24 s countdown
        await wait_status(services, meeting_id, limit_s=8)
        await services.sessions.wait_finalized(meeting_id)
        detail = await services.meetings.get(meeting_id)
        assert detail.stop_reason == "auto"
        assert detail.last_speech_at is None  # nobody ever spoke
        assert notifier.asked == 1
    finally:
        await services.stop()


def test_keep_endpoint(settings: Settings) -> None:
    app = create_app(
        settings,
        overrides=Overrides(
            secret_store=MemorySecretStore(),
            audio_backend=FakeBackend(devices=standard_devices(), default_index=0),
            source_factory=quiet,
            transcriber_factory=lambda _u: FakeTranscriber(),
            llm_factory=lambda _u: DemoLLMProvider(),
            notifier=FakeNotifier(),
        ),
    )
    with TestClient(app, base_url="http://127.0.0.1") as api:
        api.headers["Authorization"] = f"Bearer {TEST_TOKEN}"
        meeting_id = api.post("/api/meetings", json={}).json()["id"]
        assert api.post(f"/api/meetings/{meeting_id}/session/keep").status_code == 409
        assert api.post(f"/api/meetings/{meeting_id}/session/start", json={}).status_code == 200
        answer = api.post(f"/api/meetings/{meeting_id}/session/keep", json={"stop_asking": True})
        assert answer.status_code == 200
        assert answer.json()["end_detection"] is False
        bad = api.post(f"/api/meetings/{meeting_id}/session/keep", json={"later": True})
        assert bad.status_code == 422
        assert api.post(f"/api/meetings/{meeting_id}/session/stop").status_code == 200
