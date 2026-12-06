"""Session lifecycle with replayed audio and the fake transcriber."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from sqlalchemy import select

from stenivo.audio.sources import ArraySource, Source
from stenivo.config import Settings
from stenivo.domain.enums import AudioSource, MeetingStatus, RecordingMode
from stenivo.domain.meeting import MeetingCreate
from stenivo.domain.session import InvalidTransitionError, StartRequest
from stenivo.llm.fake import DemoLLMProvider
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides, Services
from stenivo.session.controller import SessionError
from stenivo.storage import models as m
from stenivo.transcription.fake import FakeTranscriber
from tests.audio_fakes import FakeBackend, silence, standard_devices, tone

SPEECH = np.concatenate([silence(0.3), tone(1.0), silence(1.5), tone(1.0), silence(1.5)])


def replay(
    audio: np.ndarray = SPEECH, fail: set[AudioSource] | None = None
) -> Callable[..., Source]:
    def factory(kind: AudioSource, device_name: str) -> Source:
        source = ArraySource(kind, audio, realtime=True, name=device_name)
        if fail and kind in fail:

            def broken() -> None:
                raise RuntimeError(f"Audio device not found: {device_name}")

            source.start = broken  # type: ignore[method-assign]
        return source

    return factory


@pytest.fixture
def make_services(
    settings: Settings,
) -> Callable[..., Any]:
    started: list[Services] = []

    async def make(**overrides: Any) -> Services:
        overrides.setdefault("source_factory", replay())
        overrides.setdefault("transcriber_factory", lambda _user: FakeTranscriber())
        overrides.setdefault("llm_factory", lambda _user: DemoLLMProvider())
        overrides.setdefault(
            "audio_backend", FakeBackend(devices=standard_devices(), default_index=0)
        )
        services = await Services.start(
            settings, MemorySecretStore(), overrides=Overrides(**overrides)
        )
        started.append(services)
        return services

    return make


@pytest.fixture
async def svc(make_services: Callable[..., Any]) -> AsyncIterator[Services]:
    services = await make_services()
    yield services
    await services.stop()


async def new_meeting(services: Services, mode: RecordingMode = RecordingMode.VIRTUAL) -> str:
    detail = await services.meetings.create(MeetingCreate(mode=mode), default_template_id="general")
    return detail.id


async def wait_for(predicate: Callable[[], bool], limit_s: float = 6.0) -> None:
    deadline = asyncio.get_running_loop().time() + limit_s
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.05)


async def test_full_lifecycle_records_transcribes_and_completes(svc: Services) -> None:
    meeting_id = await new_meeting(svc)
    sub = svc.hub.subscribe(meeting_id)
    events: list[dict[str, Any]] = []

    snapshot = await svc.sessions.start(meeting_id, StartRequest())
    assert snapshot.status is MeetingStatus.RECORDING
    assert snapshot.live
    assert {s.source for s in snapshot.sources} == {"mic", "system"}
    assert svc.sessions.active_meeting_id == meeting_id

    def collect() -> bool:
        while not sub.queue.empty():
            events.append(sub.queue.get_nowait())
        return sum(e["type"] == "transcript.final" for e in events) >= 2

    await wait_for(collect)
    paused = await svc.sessions.pause(meeting_id)
    assert paused.status is MeetingStatus.PAUSED
    assert paused.allowed_actions == ["resume", "stop"]
    resumed = await svc.sessions.resume(meeting_id)
    assert resumed.status is MeetingStatus.RECORDING
    stopped = await svc.sessions.stop(meeting_id)
    assert stopped.status is MeetingStatus.FINALIZING
    done = await svc.sessions.wait_finalized(meeting_id)
    collect()

    assert done.status is MeetingStatus.COMPLETED
    assert not done.live
    assert done.elapsed_ms > 1000
    assert svc.sessions.active_meeting_id is None
    types = {e["type"] for e in events}
    assert {"session.state", "audio.level", "source.status", "transcript.final"} <= types
    seqs = [e["seq"] for e in events]
    assert seqs == sorted(seqs)

    detail = await svc.meetings.get(meeting_id)
    assert detail.started_at is not None
    assert detail.ended_at is not None
    assert detail.counts.transcript_segments >= 2
    assert detail.transcription_provider == "fake"
    page = await svc.meetings.transcript(meeting_id, after_id=0, limit=50)
    assert {s.speaker_label for s in page.items} <= {"Me", "Others"}
    async with svc.db.session() as session:
        span = (await session.scalars(select(m.RecordingSpan))).one()
    assert span.ended_at is not None
    assert span.paused_ms >= 0


async def test_only_one_meeting_records_at_a_time(svc: Services) -> None:
    first, second = await new_meeting(svc), await new_meeting(svc)
    await svc.sessions.start(first, StartRequest())
    with pytest.raises(SessionError, match="Another meeting"):
        await svc.sessions.start(second, StartRequest())
    again = await svc.sessions.start(first, StartRequest())  # idempotent
    assert again.status is MeetingStatus.RECORDING
    await svc.sessions.stop(first)


async def test_invalid_commands(svc: Services) -> None:
    meeting_id = await new_meeting(svc)
    with pytest.raises(SessionError, match="not recording"):
        await svc.sessions.pause(meeting_id)
    await svc.sessions.start(meeting_id, StartRequest())
    await svc.sessions.pause(meeting_id)
    with pytest.raises(InvalidTransitionError):
        await svc.sessions.pause(meeting_id)
    await svc.sessions.stop(meeting_id)
    await svc.sessions.wait_finalized(meeting_id)
    with pytest.raises(SessionError, match="has ended"):
        await svc.sessions.start(meeting_id, StartRequest())


async def test_device_failure_rolls_back_to_draft(make_services: Callable[..., Any]) -> None:
    svc = await make_services(source_factory=replay(fail={AudioSource.SYSTEM}))
    try:
        meeting_id = await new_meeting(svc)
        with pytest.raises(SessionError, match="not found"):
            await svc.sessions.start(meeting_id, StartRequest())
        snapshot = await svc.sessions.snapshot(meeting_id)
        assert snapshot.status is MeetingStatus.DRAFT
        assert svc.sessions.active_meeting_id is None
    finally:
        await svc.stop()


async def test_missing_device_selection_is_explained(make_services: Callable[..., Any]) -> None:
    svc = await make_services(audio_backend=FakeBackend(devices=[]))
    try:
        meeting_id = await new_meeting(svc)
        with pytest.raises(SessionError, match="system-audio device before recording"):
            await svc.sessions.start(meeting_id, StartRequest())
    finally:
        await svc.stop()


async def test_explicit_devices_are_used(make_services: Callable[..., Any]) -> None:
    chosen: dict[AudioSource, str] = {}

    def factory(kind: AudioSource, device_name: str) -> Source:
        chosen[kind] = device_name
        return ArraySource(kind, SPEECH, realtime=True)

    svc = await make_services(source_factory=factory)
    try:
        meeting_id = await new_meeting(svc)
        await svc.sessions.start(
            meeting_id, StartRequest(mic_device="USB Headset", system_device="BlackHole 2ch")
        )
        await svc.sessions.stop(meeting_id)
        assert chosen == {AudioSource.MIC: "USB Headset", AudioSource.SYSTEM: "BlackHole 2ch"}
    finally:
        await svc.stop()


async def test_missing_speech_model_blocks_start(make_services: Callable[..., Any]) -> None:
    svc = await make_services(transcriber_factory=None)
    try:
        meeting_id = await new_meeting(svc)
        with pytest.raises(SessionError, match="speech model"):
            await svc.sessions.start(meeting_id, StartRequest())
        assert (await svc.sessions.snapshot(meeting_id)).status is MeetingStatus.DRAFT
    finally:
        await svc.stop()


async def test_crash_recovery_resume_and_finish(make_services: Callable[..., Any]) -> None:
    svc = await make_services()
    meeting_id = await new_meeting(svc)
    other_id = await new_meeting(svc)
    await svc.sessions.start(meeting_id, StartRequest())
    await asyncio.sleep(1.2)
    await svc.session_store.save_duration(meeting_id, 60_000)  # heartbeat before the crash
    # Simulate a crash: the process dies without stopping anything.
    svc.sessions._active = None  # pyright: ignore[reportPrivateUsage]
    await svc.db.close()

    restarted = await make_services()
    try:
        assert restarted.recovered == (meeting_id,)
        snap = await restarted.sessions.snapshot(meeting_id)
        assert snap.status is MeetingStatus.INTERRUPTED
        assert snap.allowed_actions == ["start", "finish"]
        assert snap.elapsed_ms == 60_000

        resumed = await restarted.sessions.start(meeting_id, StartRequest())
        assert resumed.elapsed_ms >= 60_000  # timeline continues
        await restarted.sessions.stop(meeting_id)
        async with restarted.db.session() as session:
            spans = list(
                await session.scalars(select(m.RecordingSpan).order_by(m.RecordingSpan.id))
            )
        assert len(spans) == 2
        assert all(s.ended_at is not None for s in spans)

        # A second interrupted meeting can be finished without recording more.
        await restarted.session_store.transition(other_id, "start")
        await restarted.session_store.mark_interrupted(other_id)
        finishing = await restarted.sessions.finish(other_id)
        assert finishing.status is MeetingStatus.FINALIZING
        finished = await restarted.sessions.wait_finalized(other_id)
        assert finished.status is MeetingStatus.COMPLETED
    finally:
        await restarted.stop()


async def test_shutdown_while_recording_leaves_meeting_resumable(
    make_services: Callable[..., Any],
) -> None:
    svc = await make_services()
    meeting_id = await new_meeting(svc)
    await svc.sessions.start(meeting_id, StartRequest())
    await asyncio.sleep(2.0)
    await svc.stop()
    again = await make_services()
    try:
        snap = await again.sessions.snapshot(meeting_id)
        assert snap.status is MeetingStatus.INTERRUPTED
        assert snap.elapsed_ms > 1500
        detail = await again.meetings.get(meeting_id)
        assert detail.counts.transcript_segments >= 1  # drained before exit
    finally:
        await again.stop()


async def test_raw_audio_kept_when_enabled(svc: Services, settings: Settings) -> None:
    await svc.settings.update({"keep_raw_audio": True, "audio_retention_days": 3})
    meeting_id = await new_meeting(svc, RecordingMode.IN_PERSON)
    await svc.sessions.start(meeting_id, StartRequest())
    await asyncio.sleep(1.0)
    await svc.sessions.stop(meeting_id)
    async with svc.db.session() as session:
        [audio] = list(await session.scalars(select(m.AudioFile)))
    assert audio.source == "mic"
    assert audio.expires_at is not None
    assert (settings.data_dir / audio.path).is_file()
    assert Path(audio.path).parts[:2] == ("audio", meeting_id)


async def test_raw_audio_off_by_default(svc: Services, settings: Settings) -> None:
    meeting_id = await new_meeting(svc, RecordingMode.IN_PERSON)
    await svc.sessions.start(meeting_id, StartRequest())
    await asyncio.sleep(0.5)
    await svc.sessions.stop(meeting_id)
    assert not (settings.data_dir / "audio").exists()


async def test_snapshot_reports_active_sources(svc: Services) -> None:
    meeting_id = await new_meeting(svc)
    await svc.sessions.start(meeting_id, StartRequest())

    async def states() -> set[str]:
        return {s.state for s in (await svc.sessions.snapshot(meeting_id)).sources}

    for _ in range(60):
        if await states() == {"active"}:
            break
        await asyncio.sleep(0.05)
    assert await states() == {"active"}
    await svc.sessions.stop(meeting_id)


class RecordingKeepAwake:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def hold(self) -> None:
        self.calls.append("hold")

    def release(self) -> None:
        self.calls.append("release")


async def test_keeps_the_mac_awake_only_while_recording(
    make_services: Callable[..., Any],
) -> None:
    awake = RecordingKeepAwake()
    services = await make_services(keep_awake=awake)
    meeting_id = await new_meeting(services)
    await services.sessions.start(meeting_id, StartRequest())
    assert awake.calls == ["hold"]
    await services.sessions.pause(meeting_id)
    await services.sessions.resume(meeting_id)
    await services.sessions.stop(meeting_id)
    assert awake.calls == ["hold", "release", "hold", "release"]
    await services.stop()


async def test_sleep_raises_and_later_clears_a_notice(
    svc: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    from stenivo.session import controller as ctl

    meeting_id = await new_meeting(svc)
    await svc.sessions.start(meeting_id, StartRequest())
    active = svc.sessions._active  # pyright: ignore[reportPrivateUsage]
    assert active is not None
    slept = iter([600.0, None, None])
    monkeypatch.setattr(active.sleep, "check", lambda: next(slept))
    published: list[dict[str, Any]] = []
    monkeypatch.setattr(svc.hub, "publish", lambda _m, payload: published.append(payload))

    svc.sessions._check_sleep(active)  # pyright: ignore[reportPrivateUsage]
    notice = [p for p in published if p.get("code") == "slept"]
    assert notice[-1]["active"] is True
    assert "about 10 min" in notice[-1]["message"]
    snapshot = await svc.sessions.snapshot(meeting_id)
    assert any(w.code == "slept" for s in snapshot.sources for w in s.warnings)

    svc.sessions._check_sleep(active)  # pyright: ignore[reportPrivateUsage]
    assert len([p for p in published if p.get("code") == "slept"]) == 1  # still showing
    monkeypatch.setattr(ctl, "SLEEP_NOTICE_SECONDS", 0.0)
    svc.sessions._check_sleep(active)  # pyright: ignore[reportPrivateUsage]
    assert [p for p in published if p.get("code") == "slept"][-1]["active"] is False
    await svc.sessions.stop(meeting_id)
