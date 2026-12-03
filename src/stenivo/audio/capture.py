"""One open input stream: PortAudio callback → bounded queue → 16 kHz mono chunks.

Ported from the Interview Assistant's ``AudioCapture``. The callback still
only copies and enqueues (it runs on PortAudio's real-time thread), but the
queue is now bounded: if the consumer stalls, the *oldest* audio is dropped
and counted instead of growing memory for the rest of a long meeting.
Downmixing captures both channels (some meeting apps play on one side only).
"""

from __future__ import annotations

import contextlib
import logging
import queue
import threading
import time
from collections.abc import Callable

import numpy as np
import numpy.typing as npt
import soxr  # pyright: ignore[reportMissingTypeStubs]

from stenivo.audio.backend import AudioBackend, BackendError, InputStream, RawDevice
from stenivo.audio.types import SAMPLE_RATE, Chunk

logger = logging.getLogger(__name__)

BLOCK_SECONDS = 0.064  # 1024 samples at 16 kHz, as in the Interview Assistant


class AudioCapture:
    def __init__(
        self,
        backend: AudioBackend,
        device: RawDevice,
        *,
        queue_seconds: float = 30.0,
        time_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.device = device
        self._backend = backend
        self._time = time_fn
        self._channels = max(1, min(2, device.input_channels))
        max_blocks = max(4, int(queue_seconds / BLOCK_SECONDS))
        self._queue: queue.Queue[tuple[npt.NDArray[np.float32], float]] = queue.Queue(max_blocks)
        self._stream: InputStream | None = None
        self._resampler: soxr.ResampleStream | None = None
        self._lock = threading.Lock()
        self.last_block_at: float | None = None
        self.overruns = 0  # blocks dropped because the consumer fell behind
        self.status_flags: set[str] = set()

    @property
    def running(self) -> bool:
        return self._stream is not None

    def start(self) -> None:
        if self._stream is not None:
            return
        try:
            self._stream = self._open(SAMPLE_RATE)
        except BackendError:
            # Device refuses 16 kHz: capture natively and resample in read().
            rate = round(self.device.default_samplerate)
            if rate == SAMPLE_RATE:
                raise
            self._stream = self._open(rate)
            self._resampler = soxr.ResampleStream(rate, SAMPLE_RATE, 1, dtype="float32")
        try:
            self._stream.start()
        except BackendError:
            self._stream.close()
            self._stream = None
            raise
        logger.info(
            "Audio capture started",
            extra={"device": self.device.name, "channels": self._channels},
        )

    def _open(self, rate: int) -> InputStream:
        blocksize = max(64, round(rate * BLOCK_SECONDS))
        return self._backend.open_input(
            self.device.index,
            channels=self._channels,
            samplerate=rate,
            blocksize=blocksize,
            callback=self._callback,
        )

    def _callback(self, block: npt.NDArray[np.float32], status: str | None) -> None:
        now = self._time()
        mono = block.mean(axis=1, dtype=np.float32) if block.ndim > 1 else block.astype(np.float32)
        item = (np.ascontiguousarray(mono, dtype=np.float32).copy(), now)
        self.last_block_at = now
        if status:
            self.status_flags.add(status)
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            with contextlib.suppress(queue.Empty):
                self._queue.get_nowait()
            self.overruns += 1
            self._queue.put_nowait(item)

    def read(self, timeout: float) -> Chunk | None:
        """Next chunk, or None if nothing arrived within ``timeout`` seconds."""
        try:
            samples, captured_at = (
                self._queue.get(timeout=timeout) if timeout > 0 else (self._queue.get_nowait())
            )
        except queue.Empty:
            return None
        if self._resampler is not None:
            samples = self._resampler.resample_chunk(samples).astype(np.float32, copy=False)
        return Chunk(samples=samples, captured_at=captured_at)

    def stop(self) -> None:
        """Close the stream. Already-queued audio stays readable (drain with read)."""
        with self._lock:
            stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()
            logger.info("Audio capture stopped", extra={"device": self.device.name})
