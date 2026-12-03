"""Fakes for audio tests: a controllable clock, signals, sources and backend."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np

from stenivo.audio.backend import BackendError, RawDevice, StreamCallback
from stenivo.audio.sources import SourceUnavailableError
from stenivo.audio.types import SAMPLE_RATE, Chunk, Samples
from stenivo.domain.enums import AudioSource

BLOCK = 1024


class FakeTime:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def tone(seconds: float, amplitude: float = 0.2, freq: float = 220.0) -> Samples:
    t = np.arange(round(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (amplitude * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def silence(seconds: float, level: float = 0.0) -> Samples:
    n = round(seconds * SAMPLE_RATE)
    if level == 0:
        return np.zeros(n, dtype=np.float32)
    rng = np.random.default_rng(0)
    return (level * rng.standard_normal(n)).astype(np.float32)


def blocks(samples: Samples, size: int = BLOCK) -> list[Samples]:
    return [samples[i : i + size] for i in range(0, len(samples), size)]


class ScriptedSource:
    """Delivers queued blocks, advancing fake time by each block's duration.

    ``gap(seconds)`` makes reads return None while time passes (device silent).
    """

    def __init__(self, kind: AudioSource, time: FakeTime, name: str = "fake") -> None:
        self.kind = kind
        self._time = time
        self._name = name
        self._items: deque[Samples | float] = deque()
        self.overruns = 0
        self.started = False
        self.stopped = False
        self.restart_failures = 0
        self.restarts = 0

    @property
    def device_name(self) -> str | None:
        return self._name

    def push(self, samples: Samples) -> ScriptedSource:
        self._items.extend(blocks(samples))
        return self

    def gap(self, seconds: float) -> ScriptedSource:
        self._items.append(seconds)
        return self

    @property
    def pending(self) -> int:
        return len(self._items)

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def restart(self) -> None:
        if self.restart_failures > 0:
            self.restart_failures -= 1
            raise SourceUnavailableError("still gone")
        self.restarts += 1

    def read(self, timeout: float) -> Chunk | None:
        if not self._items:
            self._time.advance(timeout)
            return None
        item = self._items[0]
        if not isinstance(item, np.ndarray):
            step = min(item, max(timeout, 0.1))
            remaining = item - step
            if remaining > 1e-9:
                self._items[0] = remaining
            else:
                self._items.popleft()
            self._time.advance(step)
            return None
        self._items.popleft()
        self._time.advance(len(item) / SAMPLE_RATE)
        return Chunk(samples=item, captured_at=self._time())


@dataclass
class FakeStream:
    callback: StreamCallback
    channels: int
    samplerate: int
    started: bool = False
    closed: bool = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.started = False

    def close(self) -> None:
        self.closed = True

    def deliver(self, block: np.ndarray, status: str | None = None) -> None:
        self.callback(block.astype(np.float32), status)


@dataclass
class FakeBackend:
    devices: list[RawDevice] = field(default_factory=list)
    default_index: int | None = None
    refuse_rates: set[int] = field(default_factory=set)
    fail_start: bool = False
    streams: list[FakeStream] = field(default_factory=list)
    reinitialized: int = 0

    def input_devices(self) -> list[RawDevice]:
        return list(self.devices)

    def default_input_index(self) -> int | None:
        return self.default_index

    def open_input(
        self,
        device_index: int,
        *,
        channels: int,
        samplerate: int,
        blocksize: int,
        callback: StreamCallback,
    ) -> FakeStream:
        if samplerate in self.refuse_rates:
            raise BackendError(f"rate {samplerate} unsupported")
        stream = FakeStream(callback, channels, samplerate)
        if self.fail_start:

            def refuse() -> None:
                raise BackendError("device busy")

            stream.start = refuse  # type: ignore[method-assign]
        self.streams.append(stream)
        return stream

    def reinitialize(self) -> None:
        self.reinitialized += 1


def standard_devices() -> list[RawDevice]:
    return [
        RawDevice(index=0, name="Built-in Microphone", input_channels=1, default_samplerate=48000),
        RawDevice(index=3, name="BlackHole 2ch", input_channels=2, default_samplerate=48000),
        RawDevice(index=5, name="USB Headset", input_channels=1, default_samplerate=44100),
    ]
