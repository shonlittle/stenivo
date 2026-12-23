"""Per-source processing: levels, echo gate, segmentation, watchdogs, recovery.

Adapted from the Interview Assistant's ``LiveListener._segment`` and
``_check_interviewer_audio``. One pipeline runs per source on its own thread;
``step()`` does one unit of work so tests can drive it deterministically.

Pipelines never block on consumers: events go to ``emit``, which must be
quick and thread-safe (the engine bridges it to asyncio in M4).
"""

from __future__ import annotations

import logging
import queue
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

import numpy as np

from stenivo.audio.clock import MeetingClock
from stenivo.audio.levels import LevelMeter, rms
from stenivo.audio.segmenter import SegmenterConfig, UtteranceSegmenter
from stenivo.audio.sources import Source, SourceUnavailableError
from stenivo.audio.types import (
    SAMPLE_RATE,
    AudioEvent,
    Chunk,
    LevelEvent,
    PartialEvent,
    Samples,
    SourceState,
    StatusEvent,
    UtteranceEvent,
    WarningCode,
    WarningEvent,
)
from stenivo.domain.enums import AudioSource

logger = logging.getLogger(__name__)

Emit = Callable[[AudioEvent], None]
AudioSink = Callable[[AudioSource, Samples], None]

ROUTING_HELP = (
    "Check that macOS Sound output is the Multi-Output Device and the meeting "
    "app's speaker is set to 'Same as System'."
)


@dataclass(frozen=True)
class PipelineConfig:
    segmenter: SegmenterConfig = field(default_factory=SegmenterConfig)
    echo_gate_seconds: float = 0.5  # 0 with headphones
    no_audio_warning_seconds: float = 20.0
    audio_lost_warning_seconds: float = 90.0
    device_lost_after_seconds: float = 2.0
    retry_interval_seconds: float = 2.0
    mic_silence_permission_seconds: float = 2.0
    level_interval_seconds: float = 0.1
    # Interim text: share in-progress speech this often (0 = off), up to this length.
    partial_interval_seconds: float = 0.0
    partial_max_seconds: float = 20.0


class ActivityTracker:
    """When a source last carried sound (monotonic time). Read across threads."""

    def __init__(self) -> None:
        self.last_active: float = -float("inf")

    def mark(self, now: float) -> None:
        self.last_active = now


class SourcePipeline:
    def __init__(
        self,
        source: Source,
        clock: MeetingClock,
        emit: Emit,
        config: PipelineConfig | None = None,
        *,
        activity: ActivityTracker | None = None,
        peer_activity: ActivityTracker | None = None,
        on_audio: AudioSink | None = None,
        time_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.source = source
        self.kind = source.kind
        self._clock = clock
        self._emit = emit
        self._cfg = config or PipelineConfig()
        self.activity = activity or ActivityTracker()
        self._peer = peer_activity
        self._on_audio = on_audio
        self._time = time_fn

        self._segmenter = UtteranceSegmenter(self.kind, self._cfg.segmenter)
        self._meter = LevelMeter(self._cfg.level_interval_seconds)
        self._commands: queue.SimpleQueue[Literal["pause", "resume", "stop"]] = queue.SimpleQueue()
        self.state = SourceState.STARTING
        self._paused = False
        self._stopping = False
        self._offset: int | None = None
        self._started_clock_s: float | None = None
        self._last_data = self._time()
        self._next_retry = 0.0
        self._last_active_clock_s: float | None = None
        self._zero_samples = 0
        self._warnings: set[WarningCode] = set()
        self._reported_overruns = 0
        self._last_partial = -float("inf")
        self._app_alert: str | None = None

    # ------------------------------------------------------------ commands

    def pause(self) -> None:
        self._commands.put("pause")

    def resume(self) -> None:
        self._commands.put("resume")

    def request_stop(self) -> None:
        """Finish: drain queued audio, flush the last utterance, then stop."""
        self._commands.put("stop")

    def run(self) -> None:
        try:
            while self.step(0.1):
                pass
        except Exception:
            logger.exception("Audio pipeline crashed", extra={"source": self.kind.value})
            self._set_state(SourceState.STOPPED, "Audio processing stopped unexpectedly")

    # ---------------------------------------------------------------- work

    def step(self, timeout: float) -> bool:
        """Process one chunk (or a timeout). Returns False once stopped."""
        if self.state is SourceState.STARTING:
            self._last_data = self._time()
            self._started_clock_s = self._clock.seconds()
            self._set_state(SourceState.ACTIVE)

        self._apply_commands()
        if self._stopping:
            self._drain()
            return False

        chunk = self.source.read(timeout)
        now = self._time()
        if chunk is not None:
            self._last_data = now
            self._process(chunk, now)
        else:
            self._check_device(now)
        self._check_watchdog()
        self._check_overruns()
        return True

    def _apply_commands(self) -> None:
        while True:
            try:
                command = self._commands.get_nowait()
            except queue.Empty:
                return
            if command == "pause" and not self._paused:
                self._flush()
                self._paused = True
                if self.state is SourceState.ACTIVE:
                    self._set_state(SourceState.PAUSED)
            elif command == "resume" and self._paused:
                self._paused = False
                self._resync()
                if self.state is SourceState.PAUSED:
                    self._set_state(SourceState.ACTIVE)
            elif command == "stop":
                self._stopping = True

    def _process(self, chunk: Chunk, now: float) -> None:
        if self._paused or self.state is SourceState.LOST:
            return
        samples = chunk.samples
        if self._offset is None:
            # Place the first block by when it was captured, not when it is read:
            # audio queued while other sources were still starting would
            # otherwise be stamped late.
            self._offset = max(0, self._clock.samples_at(chunk.captured_at) - len(samples))
        if self._on_audio is not None:
            self._on_audio(self.kind, samples)

        level = self._meter.update(samples, now)
        if level is not None:
            self._emit(LevelEvent(self.kind, level=level[0], peak=level[1]))

        if rms(samples) >= self._cfg.segmenter.silence_rms:
            self.activity.mark(now)
            self._last_active_clock_s = self._clock.seconds()

        if self.kind is AudioSource.MIC:
            self._check_mic_permission(samples)

        utterance = self._segmenter.feed(samples, self._offset, force_silent=self._is_echo(now))
        self._offset += len(samples)
        if utterance is not None:
            self._emit(UtteranceEvent(utterance))
            self._last_partial = now
        else:
            self._maybe_partial(now)

    def _maybe_partial(self, now: float) -> None:
        interval = self._cfg.partial_interval_seconds
        if interval <= 0 or not self._segmenter.has_speech or now - self._last_partial < interval:
            return
        partial = self._segmenter.peek()
        if partial is None or partial.duration_ms > self._cfg.partial_max_seconds * 1000:
            return
        self._last_partial = now
        self._emit(PartialEvent(partial))

    def _is_echo(self, now: float) -> bool:
        """Mic audio while the other side is talking is speaker bleed (IA's echo gate)."""
        if self.kind is not AudioSource.MIC or self._peer is None:
            return False
        gate = self._cfg.echo_gate_seconds
        return gate > 0 and now - self._peer.last_active < gate

    def _flush(self) -> None:
        utterance = self._segmenter.flush()
        if utterance is not None:
            self._emit(UtteranceEvent(utterance))

    def _resync(self) -> None:
        """After a pause or outage, continue at the meeting clock's position."""
        self._segmenter.discard()
        if self._offset is not None:
            self._offset = max(self._offset, self._clock.samples())

    def _drain(self) -> None:
        while (chunk := self.source.read(0)) is not None:
            self._process(chunk, self._time())
        self._flush()
        self._set_state(SourceState.STOPPED)

    # ------------------------------------------------------------ recovery

    def _check_device(self, now: float) -> None:
        if self.state is SourceState.LOST:
            if now >= self._next_retry:
                self._try_restart(now)
            return
        if now - self._last_data >= self._cfg.device_lost_after_seconds:
            self._flush()
            self._set_state(SourceState.LOST, "Audio device stopped responding; reconnecting…")
            self._warn("device_lost", f"{self._label()} disconnected. Reconnecting…")
            self._next_retry = now + self._cfg.retry_interval_seconds

    def _try_restart(self, now: float) -> None:
        try:
            self.source.restart()
        except SourceUnavailableError:
            self._next_retry = now + self._cfg.retry_interval_seconds
            return
        self._last_data = self._time()
        self._resync()
        self._set_state(SourceState.PAUSED if self._paused else SourceState.ACTIVE)
        self._clear("device_lost")

    # ------------------------------------------------------------ warnings

    def _check_watchdog(self) -> None:
        """Silent system audio almost always means a routing mistake (from IA)."""
        if (
            self.kind is not AudioSource.SYSTEM
            or self._paused
            or self.state is not SourceState.ACTIVE
            or self._started_clock_s is None
        ):
            return
        if getattr(self.source, "permission_suspect", False):
            self._warn("system_audio_permission", getattr(self.source, "permission_help", ""))
        else:
            self._clear("system_audio_permission")
        alert: str | None = getattr(self.source, "app_alert", None)
        if alert != self._app_alert:
            self._app_alert = alert
            self._clear("app_not_heard")
        if alert is not None:
            # Says more than "no system audio", so it replaces those warnings.
            self._warn("app_not_heard", alert)
            self._clear("no_system_audio")
            self._clear("system_audio_lost")
            return
        help_text: str = getattr(self.source, "routing_help", ROUTING_HELP)
        now_s = self._clock.seconds()
        if self._last_active_clock_s is None:
            silent_for = now_s - self._started_clock_s
            code: WarningCode = "no_system_audio"
            limit = self._cfg.no_audio_warning_seconds
            message = f"No system audio since recording started. {help_text}"
        else:
            silent_for = now_s - self._last_active_clock_s
            code = "system_audio_lost"
            limit = self._cfg.audio_lost_warning_seconds
            message = f"No system audio for {int(silent_for)} seconds. {help_text}"
        if silent_for >= limit:
            self._warn(code, message)
        elif silent_for < 1:
            self._clear("no_system_audio")
            self._clear("system_audio_lost")

    def _check_mic_permission(self, samples: Samples) -> None:
        """macOS delivers exact digital silence when microphone access is denied."""
        if np.any(samples):
            self._zero_samples = 0
            self._clear("mic_permission")
            return
        self._zero_samples += len(samples)
        if self._zero_samples >= self._cfg.mic_silence_permission_seconds * SAMPLE_RATE:
            self._warn(
                "mic_permission",
                "The microphone is sending no signal. Check System Settings > Privacy & "
                "Security > Microphone, and that the mic is not muted.",
            )

    def _check_overruns(self) -> None:
        overruns = self.source.overruns
        if overruns > self._reported_overruns:
            self._reported_overruns = overruns
            logger.warning(
                "Audio dropped: processing fell behind",
                extra={"source": self.kind.value, "overruns": overruns},
            )
            self._emit(
                WarningEvent(
                    self.kind, "overrun", "Some audio was dropped because processing fell behind."
                )
            )

    # -------------------------------------------------------------- events

    def _label(self) -> str:
        return "Microphone" if self.kind is AudioSource.MIC else "System audio device"

    def _set_state(self, state: SourceState, message: str | None = None) -> None:
        if state is self.state and message is None:
            return
        self.state = state
        self._emit(StatusEvent(self.kind, state, self.source.device_name, message))

    def _warn(self, code: WarningCode, message: str) -> None:
        if code not in self._warnings:
            self._warnings.add(code)
            logger.warning("Audio warning", extra={"source": self.kind.value, "code": code})
            self._emit(WarningEvent(self.kind, code, message))

    def _clear(self, code: WarningCode) -> None:
        if code in self._warnings:
            self._warnings.discard(code)
            self._emit(WarningEvent(self.kind, code, "", active=False))
