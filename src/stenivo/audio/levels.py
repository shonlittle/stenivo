"""Signal levels for silence detection and UI meters."""

from __future__ import annotations

import math

import numpy as np

from stenivo.audio.types import Samples

FLOOR_DBFS = -60.0


def rms(samples: Samples) -> float:
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))


def dbfs(value: float) -> float:
    return FLOOR_DBFS if value <= 0 else max(FLOOR_DBFS, 20 * math.log10(value))


def meter_level(value: float) -> float:
    """Map RMS to 0..1 on a dB scale so quiet speech still moves the meter."""
    return (dbfs(value) - FLOOR_DBFS) / -FLOOR_DBFS


class LevelMeter:
    """Throttled level reporting with a decaying peak hold."""

    def __init__(self, interval_s: float = 0.1, peak_decay_per_s: float = 0.6) -> None:
        self._interval = interval_s
        self._decay = peak_decay_per_s
        self._last_emit = -math.inf
        self._last_update: float | None = None
        self._peak = 0.0
        self._window_max = 0.0

    def update(self, samples: Samples, now: float) -> tuple[float, float] | None:
        """Feed a block; returns ``(level, peak)`` at most every ``interval_s``."""
        level = meter_level(rms(samples))
        if self._last_update is not None:
            self._peak = max(0.0, self._peak - self._decay * (now - self._last_update))
        self._last_update = now
        self._peak = max(self._peak, level)
        self._window_max = max(self._window_max, level)
        if now - self._last_emit < self._interval:
            return None
        self._last_emit = now
        result = (self._window_max, self._peak)
        self._window_max = 0.0
        return result
