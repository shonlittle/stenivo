"""Capture engine: runs the sources a recording mode needs.

The session controller (M4) owns one engine per active meeting and bridges
its thread-side events into asyncio. The engine itself knows nothing about
meetings, storage or transcription.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from stenivo.audio.clock import MeetingClock
from stenivo.audio.pipeline import ActivityTracker, AudioSink, Emit, PipelineConfig, SourcePipeline
from stenivo.audio.segmenter import SegmenterConfig
from stenivo.audio.sources import Source
from stenivo.config import Settings
from stenivo.domain.enums import AudioSource, RecordingMode

logger = logging.getLogger(__name__)

MODE_SOURCES: dict[RecordingMode, tuple[AudioSource, ...]] = {
    RecordingMode.VIRTUAL: (AudioSource.MIC, AudioSource.SYSTEM),
    RecordingMode.IN_PERSON: (AudioSource.MIC,),
    RecordingMode.SYSTEM_ONLY: (AudioSource.SYSTEM,),
}


class CaptureError(RuntimeError):
    pass


@dataclass(frozen=True)
class DeviceSelection:
    mic: str | None = None
    system: str | None = None

    def for_source(self, source: AudioSource) -> str | None:
        return self.mic if source is AudioSource.MIC else self.system


def pipeline_config(
    settings: Settings, *, echo_gate_seconds: float | None = None
) -> PipelineConfig:
    return PipelineConfig(
        segmenter=SegmenterConfig(
            silence_rms=settings.silence_rms,
            silence_seconds=settings.silence_seconds,
            min_utterance_seconds=settings.min_utterance_seconds,
            max_utterance_seconds=settings.max_utterance_seconds,
            soft_max_utterance_seconds=settings.soft_max_utterance_seconds,
            soft_silence_seconds=settings.soft_silence_seconds,
        ),
        echo_gate_seconds=(
            settings.echo_gate_seconds if echo_gate_seconds is None else echo_gate_seconds
        ),
        no_audio_warning_seconds=settings.no_audio_warning_seconds,
        audio_lost_warning_seconds=settings.audio_lost_warning_seconds,
        partial_interval_seconds=settings.interim_interval_seconds,
    )


def validate_selection(mode: RecordingMode, devices: DeviceSelection) -> None:
    needed = MODE_SOURCES[mode]
    names = {AudioSource.MIC: "a microphone", AudioSource.SYSTEM: "a system-audio device"}
    missing = [names[s] for s in needed if not devices.for_source(s)]
    if missing:
        raise CaptureError(f"Choose {' and '.join(missing)} before recording.")
    if mode is RecordingMode.VIRTUAL and devices.mic == devices.system:
        raise CaptureError(
            "The microphone and system audio need to be different devices. "
            "For call audio choose BlackHole (see the README)."
        )


class CaptureEngine:
    def __init__(
        self,
        sources: dict[AudioSource, Source],
        emit: Emit,
        config: PipelineConfig | None = None,
        *,
        clock: MeetingClock | None = None,
        on_audio: AudioSink | None = None,
        time_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        if not sources:
            raise CaptureError("No audio sources")
        self.clock = clock or MeetingClock(time_fn)
        self._sources = sources
        activity = {kind: ActivityTracker() for kind in sources}
        self.pipelines = {
            kind: SourcePipeline(
                source,
                self.clock,
                emit,
                config,
                activity=activity[kind],
                # The mic is gated by system audio activity (echo gate).
                peer_activity=activity.get(AudioSource.SYSTEM) if kind is AudioSource.MIC else None,
                on_audio=on_audio,
                time_fn=time_fn,
            )
            for kind, source in sources.items()
        }
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()
        self.running = False

    def start(self) -> None:
        with self._lock:
            if self.running:
                return
            # Time zero is when the first source opens, not when the last one is
            # ready: a slow source (the tap helper takes ~3 s) must not shift the
            # timeline of one that already delivers audio.
            opened_at = self.clock.now()
            started: list[Source] = []
            try:
                for source in self._sources.values():
                    source.start()
                    started.append(source)
            except Exception as exc:
                for source in started:
                    source.stop()
                raise CaptureError(str(exc)) from exc
            self.clock.start(at=opened_at)
            self._threads = [
                threading.Thread(target=p.run, name=f"audio-{kind.value}", daemon=True)
                for kind, p in self.pipelines.items()
            ]
            for thread in self._threads:
                thread.start()
            self.running = True
        logger.info("Capture started", extra={"sources": [k.value for k in self._sources]})

    def pause(self) -> None:
        self.clock.pause()
        for pipeline in self.pipelines.values():
            pipeline.pause()

    def resume(self) -> None:
        self.clock.resume()
        for pipeline in self.pipelines.values():
            pipeline.resume()

    def stop(self, timeout: float = 10.0) -> None:
        """Close devices, then let each pipeline drain and flush its last utterance."""
        with self._lock:
            if not self.running:
                return
            for source in self._sources.values():
                source.stop()
            for pipeline in self.pipelines.values():
                pipeline.request_stop()
            for thread in self._threads:
                thread.join(timeout)
                if thread.is_alive():
                    logger.error("Audio thread did not stop", extra={"thread": thread.name})
            self._threads = []
            self.clock.pause()
            self.running = False
        logger.info("Capture stopped")
