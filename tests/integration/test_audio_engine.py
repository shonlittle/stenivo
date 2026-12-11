"""Capture engine with real threads, the FLAC recorder, the devices API and a soak test."""

from __future__ import annotations

import gc
import threading
import time
import tracemalloc
from pathlib import Path

import httpx
import numpy as np
import pytest
import soundfile  # pyright: ignore[reportMissingTypeStubs]

from stenivo.app import create_app
from stenivo.audio.backend import BackendError
from stenivo.audio.clock import MeetingClock
from stenivo.audio.engine import (
    CaptureEngine,
    CaptureError,
    DeviceSelection,
    pipeline_config,
    validate_selection,
)
from stenivo.audio.pipeline import PipelineConfig, SourcePipeline
from stenivo.audio.recorder import FlacRecorder
from stenivo.audio.segmenter import SegmenterConfig
from stenivo.audio.sources import ArraySource, Source
from stenivo.audio.types import AudioEvent, Chunk, SourceState, StatusEvent, UtteranceEvent
from stenivo.config import Settings
from stenivo.domain.enums import AudioSource, RecordingMode
from stenivo.secrets import MemorySecretStore
from tests.audio_fakes import FakeBackend, FakeTime, ScriptedSource, silence, standard_devices, tone

FAST = PipelineConfig(
    segmenter=SegmenterConfig(silence_seconds=0.5, min_utterance_seconds=0.3, preroll_seconds=0),
    device_lost_after_seconds=30,
)


class Collector:
    def __init__(self) -> None:
        self.events: list[AudioEvent] = []
        self._lock = threading.Lock()

    def __call__(self, event: AudioEvent) -> None:
        with self._lock:
            self.events.append(event)

    def utterances(self, kind: AudioSource) -> list[UtteranceEvent]:
        return [
            e for e in self.events if isinstance(e, UtteranceEvent) and e.utterance.source is kind
        ]


@pytest.mark.parametrize(
    ("mode", "devices", "ok"),
    [
        (RecordingMode.VIRTUAL, DeviceSelection("Mic", "BlackHole"), True),
        (RecordingMode.VIRTUAL, DeviceSelection("Mic", None), False),
        (RecordingMode.VIRTUAL, DeviceSelection("Same", "Same"), False),
        (RecordingMode.IN_PERSON, DeviceSelection("Mic", None), True),
        (RecordingMode.IN_PERSON, DeviceSelection(None, "BlackHole"), False),
        (RecordingMode.SYSTEM_ONLY, DeviceSelection(None, "BlackHole"), True),
    ],
)
def test_validate_selection(mode: RecordingMode, devices: DeviceSelection, ok: bool) -> None:
    if ok:
        validate_selection(mode, devices)
    else:
        with pytest.raises(CaptureError):
            validate_selection(mode, devices)


def test_pipeline_config_uses_settings() -> None:
    settings = Settings(_env_file=None, silence_seconds=2.0, echo_gate_seconds=0.0)  # pyright: ignore[reportCallIssue]
    config = pipeline_config(settings)
    assert config.segmenter.silence_seconds == 2.0
    assert config.echo_gate_seconds == 0.0
    assert pipeline_config(settings, echo_gate_seconds=0.3).echo_gate_seconds == 0.3


def test_engine_runs_both_sources_on_threads_and_drains_on_stop(tmp_path: Path) -> None:
    mic_audio = np.concatenate([tone(0.6), silence(0.7), tone(0.6)])  # ends mid-speech
    system_audio = np.concatenate([silence(0.3), tone(0.8, freq=440), silence(0.7)])
    sources: dict[AudioSource, Source] = {
        AudioSource.MIC: ArraySource(AudioSource.MIC, mic_audio, realtime=True),
        AudioSource.SYSTEM: ArraySource(AudioSource.SYSTEM, system_audio, realtime=True),
    }
    events = Collector()
    recorder = FlacRecorder(tmp_path, "meeting-1")
    engine = CaptureEngine(
        sources,
        events,
        PipelineConfig(segmenter=FAST.segmenter, echo_gate_seconds=0, device_lost_after_seconds=30),
        on_audio=recorder.write,
    )
    engine.start()
    time.sleep(2.2)
    engine.stop()
    files = recorder.close()

    mic = events.utterances(AudioSource.MIC)
    system = events.utterances(AudioSource.SYSTEM)
    assert len(mic) == 2  # the second one is flushed by stop()
    assert len(system) == 1
    assert mic[0].utterance.start_ms < 200
    assert system[0].utterance.start_ms == pytest.approx(300, abs=200)
    stopped = {
        e.source
        for e in events.events
        if isinstance(e, StatusEvent) and e.state is SourceState.STOPPED
    }
    assert stopped == {AudioSource.MIC, AudioSource.SYSTEM}
    assert not engine.running

    by_source = {f.source: f for f in files}
    data, rate = soundfile.read(tmp_path / by_source[AudioSource.MIC].relative_path)
    assert rate == 16_000
    assert len(data) == pytest.approx(len(mic_audio), abs=2048)
    assert by_source[AudioSource.SYSTEM].relative_path.startswith("audio/meeting-1/")


class QueuedSource(ArraySource):
    """Like a sound card: blocks queue up from start(), stamped when they were captured."""

    def __init__(self, kind: AudioSource, samples: np.ndarray, *, start_delay: float = 0.0) -> None:
        super().__init__(kind, samples)
        self._delay = start_delay
        self._t0 = 0.0
        self._index = 0

    def start(self) -> None:
        time.sleep(self._delay)  # e.g. the tap helper getting ready
        super().start()
        self._t0 = time.monotonic()

    def read(self, timeout: float) -> Chunk | None:
        block = 1024
        captured_at = self._t0 + (self._index + 1) * block / 16_000
        if self.exhausted or captured_at > time.monotonic():
            time.sleep(min(timeout, 0.01))
            return None
        samples = self._samples[self._index * block : (self._index + 1) * block]
        self._index += 1
        self._pos = self._index * block
        return Chunk(samples=samples, captured_at=captured_at)


def test_a_slow_starting_source_does_not_shift_the_other_ones_timeline() -> None:
    # The mic opens first; system audio takes 0.8 s to start (the tap helper
    # takes ~3 s in a real call). Mic audio queued meanwhile must stay at
    # its real time, and system audio must start at 0.8 s, not at zero.
    mic_audio = np.concatenate([tone(0.6), silence(2.0)])
    system_audio = np.concatenate([silence(0.3), tone(0.8, freq=440), silence(1.0)])
    sources: dict[AudioSource, Source] = {
        AudioSource.MIC: QueuedSource(AudioSource.MIC, mic_audio),
        AudioSource.SYSTEM: QueuedSource(AudioSource.SYSTEM, system_audio, start_delay=0.8),
    }
    events = Collector()
    engine = CaptureEngine(
        sources,
        events,
        PipelineConfig(segmenter=FAST.segmenter, echo_gate_seconds=0, device_lost_after_seconds=30),
    )
    engine.start()
    time.sleep(3.0)
    engine.stop()

    [mic] = events.utterances(AudioSource.MIC)
    [system] = events.utterances(AudioSource.SYSTEM)
    assert mic.utterance.start_ms < 200
    assert system.utterance.start_ms == pytest.approx(1100, abs=250)


def test_engine_pause_resume_controls_clock() -> None:
    sources: dict[AudioSource, Source] = {
        AudioSource.MIC: ArraySource(AudioSource.MIC, silence(5.0), realtime=True)
    }
    engine = CaptureEngine(sources, Collector(), FAST)
    engine.start()
    time.sleep(0.2)
    engine.pause()
    paused_at = engine.clock.seconds()
    time.sleep(0.3)
    assert engine.clock.seconds() == pytest.approx(paused_at)
    resumed_at = time.monotonic()
    engine.resume()
    time.sleep(0.1)
    engine.stop()
    ran = time.monotonic() - resumed_at
    # Only the time since resume counts; the 0.3 s pause does not. Bounds come
    # from measured wall time, so a slow CI runner can't break the test.
    assert paused_at < engine.clock.seconds() <= paused_at + ran + 0.02


def test_engine_start_failure_releases_started_sources() -> None:
    time_fn = FakeTime()
    ok = ScriptedSource(AudioSource.MIC, time_fn)

    class Broken(ScriptedSource):
        def start(self) -> None:
            raise RuntimeError("Audio device not found: BlackHole")

    engine = CaptureEngine(
        {AudioSource.MIC: ok, AudioSource.SYSTEM: Broken(AudioSource.SYSTEM, time_fn)},
        Collector(),
    )
    with pytest.raises(CaptureError, match="BlackHole"):
        engine.start()
    assert ok.started
    assert ok.stopped
    assert not engine.running


def test_recorder_files_are_private(tmp_path: Path) -> None:
    recorder = FlacRecorder(tmp_path, "m")
    recorder.write(AudioSource.MIC, tone(0.5))
    [recorded] = recorder.close()
    path = tmp_path / recorded.relative_path
    assert path.stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "audio" / "m").stat().st_mode & 0o777 == 0o700
    assert recorded.bytes > 0
    recorder.write(AudioSource.MIC, tone(0.1))  # ignored after close


# ---------------------------------------------------------------- devices API


async def test_devices_api(settings: Settings, auth: dict[str, str]) -> None:
    backend = FakeBackend(devices=standard_devices(), default_index=0)
    app = create_app(settings, secret_store=MemorySecretStore(), audio_backend=backend)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
        ) as client,
    ):
        assert (await client.get("/api/devices")).status_code == 401
        body = (await client.get("/api/devices", headers=auth)).json()
        assert body["default_mic"] == "Built-in Microphone"
        assert body["suggested_system"] == "BlackHole 2ch"
        assert len(body["devices"]) == 3
        await client.get("/api/devices", params={"refresh": "true"}, headers=auth)
        assert backend.reinitialized == 1

        def broken() -> list[object]:
            raise BackendError("PortAudio is not available on this system")

        backend.input_devices = broken  # type: ignore[method-assign]
        response = await client.get("/api/devices", headers=auth)
        assert response.status_code == 503
        assert "PortAudio" in response.json()["detail"]


# ----------------------------------------------------------------------- soak


def _soak(minutes: float) -> tuple[int, int]:
    """Run a talk/pause pattern through a pipeline; return (utterances, peak KiB)."""
    time_fn = FakeTime()
    clock = MeetingClock(time_fn)
    clock.start()
    source = ScriptedSource(AudioSource.SYSTEM, time_fn)
    count = 0

    def emit(event: AudioEvent) -> None:
        nonlocal count
        if isinstance(event, UtteranceEvent):
            count += 1

    pipeline = SourcePipeline(source, clock, emit, PipelineConfig(), time_fn=time_fn)
    pattern = np.concatenate([tone(8.0), silence(2.0)])  # 10 s of conversation
    gc.collect()
    tracemalloc.start()
    try:
        for _ in range(round(minutes * 6)):
            source.push(pattern)
            while source.pending:
                pipeline.step(0.1)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return count, peak // 1024


def test_memory_stays_bounded_over_a_long_meeting() -> None:
    utterances, peak_kib = _soak(minutes=10)
    assert utterances == 60
    assert peak_kib < 4_000  # one utterance buffer, not the whole meeting


@pytest.mark.slow
def test_two_hour_meeting_memory_is_flat() -> None:
    _, short_peak = _soak(minutes=10)
    utterances, long_peak = _soak(minutes=120)
    assert utterances == 720
    assert long_peak < short_peak * 1.5
