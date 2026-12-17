"""Audio sources: where a pipeline's chunks come from.

``DeviceSource`` wraps a live input device and can re-open it after the
device disappears. ``ArraySource`` replays samples (tests, demos, e2e).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

import numpy as np
import soundfile  # pyright: ignore[reportMissingTypeStubs]
import soxr  # pyright: ignore[reportMissingTypeStubs]

from stenivo.audio.backend import AudioBackend, BackendError
from stenivo.audio.capture import AudioCapture
from stenivo.audio.devices import find_device
from stenivo.audio.types import SAMPLE_RATE, Chunk, Samples
from stenivo.domain.enums import AudioSource

logger = logging.getLogger(__name__)


class SourceUnavailableError(RuntimeError):
    pass


class Source(Protocol):
    kind: AudioSource

    @property
    def device_name(self) -> str | None: ...
    @property
    def overruns(self) -> int: ...
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def read(self, timeout: float) -> Chunk | None: ...
    def restart(self) -> None:
        """Re-acquire the device after it was lost. Raises SourceUnavailableError."""
        ...


class DeviceSource:
    def __init__(
        self,
        backend: AudioBackend,
        kind: AudioSource,
        device_name: str,
        *,
        queue_seconds: float = 30.0,
        time_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.kind = kind
        self._backend = backend
        self._wanted = device_name
        self._queue_seconds = queue_seconds
        self._time = time_fn
        self._capture: AudioCapture | None = None
        self._overruns_before = 0

    @property
    def device_name(self) -> str | None:
        return self._capture.device.name if self._capture else self._wanted

    @property
    def overruns(self) -> int:
        return self._overruns_before + (self._capture.overruns if self._capture else 0)

    def start(self) -> None:
        device = find_device(self._backend, self._wanted)
        if device is None:
            raise SourceUnavailableError(
                f"{self._wanted} is not connected. Plug it in or choose another device."
            )
        capture = AudioCapture(
            self._backend, device, queue_seconds=self._queue_seconds, time_fn=self._time
        )
        try:
            capture.start()
        except BackendError as exc:
            raise SourceUnavailableError(str(exc)) from exc
        self._capture = capture

    def read(self, timeout: float) -> Chunk | None:
        if self._capture is None:
            if timeout > 0:
                time.sleep(timeout)
            return None
        return self._capture.read(timeout)

    def stop(self) -> None:
        if self._capture is not None:
            self._capture.stop()

    def restart(self) -> None:
        old = self._capture
        if old is not None:
            old.stop()
            self._overruns_before += old.overruns
            self._capture = None
        try:
            self._backend.reinitialize()
        except Exception as exc:
            raise SourceUnavailableError("Could not rescan audio devices") from exc
        self.start()


def load_samples(path: Path) -> Samples:
    """An audio file as 16 kHz mono float32."""
    data, rate = soundfile.read(path, dtype="float32", always_2d=True)
    mono = data.mean(axis=1).astype(np.float32)
    if rate != SAMPLE_RATE:
        mono = soxr.resample(mono, rate, SAMPLE_RATE).astype(np.float32)
    return mono


class ArraySource:
    """Replays samples in fixed blocks, then reports silence-free emptiness.

    With ``realtime=True`` blocks arrive at the speed of real audio.
    """

    def __init__(
        self,
        kind: AudioSource,
        samples: Samples,
        *,
        block: int = 1024,
        realtime: bool = False,
        name: str = "test",
        time_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.kind = kind
        self._samples = samples.astype(np.float32, copy=False)
        self._block = block
        self._realtime = realtime
        self._name = name
        self._time = time_fn
        self._pos = 0
        self._running = False
        self._next_at = 0.0

    @classmethod
    def from_file(cls, kind: AudioSource, path: Path, **kwargs: object) -> ArraySource:
        return cls(kind, load_samples(path), **kwargs)  # type: ignore[arg-type]

    @property
    def device_name(self) -> str | None:
        return self._name

    @property
    def overruns(self) -> int:
        return 0

    @property
    def exhausted(self) -> bool:
        return self._pos >= len(self._samples)

    def start(self) -> None:
        self._running = True
        self._next_at = self._time()

    def stop(self) -> None:
        self._running = False

    def restart(self) -> None:
        self._running = True

    def read(self, timeout: float) -> Chunk | None:
        if self.exhausted or (not self._running and self._realtime):
            if timeout > 0:
                time.sleep(min(timeout, 0.01))
            return None
        if self._realtime:
            wait = self._next_at - self._time()
            if wait > timeout:
                time.sleep(max(0.0, timeout))
                return None
            if wait > 0:
                time.sleep(wait)
            self._next_at += self._block / SAMPLE_RATE
        block = self._samples[self._pos : self._pos + self._block]
        self._pos += self._block
        return Chunk(samples=block, captured_at=self._time())


class SyntheticSource(ArraySource):
    """Endless, speech-like bursts in real time: demos and end-to-end tests
    without microphones (``STENIVO_AUDIO_BACKEND=synthetic``)."""

    def __init__(
        self,
        kind: AudioSource,
        *,
        talk_seconds: float = 1.6,
        pause_seconds: float = 1.6,
        offset_seconds: float = 0.0,
        frequency: float = 220.0,
        cycle: Samples | None = None,
        talk_limit_seconds: float | None = None,
    ) -> None:
        if cycle is None:
            n_talk = round(talk_seconds * SAMPLE_RATE)
            n_pause = round(pause_seconds * SAMPLE_RATE)
            t = np.arange(n_talk) / SAMPLE_RATE
            burst = (0.2 * np.sin(2 * np.pi * frequency * t)).astype(np.float32)
            cycle = np.concatenate([burst, np.zeros(n_pause, dtype=np.float32)])
        lead = np.zeros(round(offset_seconds * SAMPLE_RATE), dtype=np.float32)
        self._cycle = cycle.astype(np.float32, copy=False)
        # After the limit only silence follows (tests of meeting-end detection).
        self._talk_left: int | None = (
            None if talk_limit_seconds is None else round(talk_limit_seconds * SAMPLE_RATE)
        )
        super().__init__(
            kind, np.concatenate([lead, self._next_cycle()]), realtime=True, name="Synthetic"
        )

    def _next_cycle(self) -> Samples:
        if self._talk_left is None:
            return self._cycle
        if self._talk_left <= 0:
            return np.zeros(len(self._cycle), dtype=np.float32)
        self._talk_left -= len(self._cycle)
        return self._cycle

    @classmethod
    def looping(cls, kind: AudioSource, path: Path) -> SyntheticSource:
        """Loop a recorded clip forever (soak tests with real speech)."""
        return cls(kind, cycle=load_samples(path))

    def read(self, timeout: float) -> Chunk | None:
        # Refill before the last partial block: a short block would leave the
        # real-time pacing a block ahead of the audio, and timestamps would
        # fall further behind the clock on every loop (found by the soak test).
        while len(self._samples) - self._pos < self._block:
            self._samples = np.concatenate([self._samples[self._pos :], self._next_cycle()])
            self._pos = 0
        return super().read(timeout)
