"""The meeting clock: elapsed recording time, excluding pauses.

Transcript timestamps and the UI timer both come from here, so "00:12:05" in
the transcript is 12 minutes of *recorded* meeting, however long it was paused.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from stenivo.audio.types import SAMPLE_RATE


class MeetingClock:
    def __init__(self, time_fn: Callable[[], float] = time.monotonic, offset_ms: int = 0) -> None:
        self._time = time_fn
        self._lock = threading.Lock()
        self._offset = offset_ms / 1000  # resumed meetings continue their timeline
        self._started_at: float | None = None
        self._paused_at: float | None = None
        self._paused_total = 0.0

    def start(self) -> None:
        with self._lock:
            if self._started_at is None:
                self._started_at = self._time()

    def pause(self) -> None:
        with self._lock:
            if self._started_at is not None and self._paused_at is None:
                self._paused_at = self._time()

    def resume(self) -> None:
        with self._lock:
            if self._paused_at is not None:
                self._paused_total += self._time() - self._paused_at
                self._paused_at = None

    @property
    def paused(self) -> bool:
        return self._paused_at is not None

    def seconds(self) -> float:
        with self._lock:
            if self._started_at is None:
                return self._offset
            end = self._paused_at if self._paused_at is not None else self._time()
            return self._offset + end - self._started_at - self._paused_total

    def ms(self) -> int:
        return round(self.seconds() * 1000)

    def samples(self) -> int:
        return round(self.seconds() * SAMPLE_RATE)
