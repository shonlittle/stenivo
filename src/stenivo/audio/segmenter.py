"""Silence-based utterance segmentation.

Ported from the Interview Assistant's ``UtteranceSegmenter`` (proven on real
calls) with three changes: parameters are injected instead of read from a
global config, every utterance carries meeting-clock timestamps, and a short
pre-roll keeps the first syllable that rises out of the silence threshold.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

from stenivo.audio.levels import rms
from stenivo.audio.types import SAMPLE_RATE, Samples, Utterance, samples_to_ms
from stenivo.domain.enums import AudioSource


@dataclass(frozen=True)
class SegmenterConfig:
    silence_rms: float = 0.01  # float32 input; IA's int16 threshold never fired
    silence_seconds: float = 1.2
    min_utterance_seconds: float = 0.8
    max_utterance_seconds: float = 45.0
    preroll_seconds: float = 0.2
    # Once a line is this long, a shorter pause also ends it: in a quick
    # back-and-forth nobody pauses 1.2 s, and lines otherwise ran to the
    # 45 s cap before any final text appeared (M9 in-person soak test).
    soft_max_utterance_seconds: float = 6.0
    soft_silence_seconds: float = 0.5


class UtteranceSegmenter:
    """Accumulates chunks and emits one utterance per pause."""

    def __init__(self, source: AudioSource, config: SegmenterConfig | None = None) -> None:
        self.source = source
        cfg = config or SegmenterConfig()
        self._silence_rms = cfg.silence_rms
        self._silence_limit = int(cfg.silence_seconds * SAMPLE_RATE)
        self._min_samples = int(cfg.min_utterance_seconds * SAMPLE_RATE)
        self._max_samples = int(cfg.max_utterance_seconds * SAMPLE_RATE)
        self._preroll_samples = int(cfg.preroll_seconds * SAMPLE_RATE)
        self._soft_max_samples = int(cfg.soft_max_utterance_seconds * SAMPLE_RATE)
        self._soft_silence = int(cfg.soft_silence_seconds * SAMPLE_RATE)
        self._preroll: deque[tuple[int, Samples]] = deque()
        self._preroll_len = 0
        self._reset()

    @property
    def has_speech(self) -> bool:
        return self._has_speech

    def _reset(self) -> None:
        self._buffer: list[Samples] = []
        self._buffered = 0
        self._silence = 0
        self._has_speech = False
        self._start: int = 0

    def feed(self, chunk: Samples, offset: int, *, force_silent: bool = False) -> Utterance | None:
        """Add a mono chunk that starts at ``offset`` samples on the meeting clock."""
        is_silent = force_silent or rms(chunk) < self._silence_rms

        if not self._has_speech:
            if is_silent:
                self._remember_preroll(offset, chunk)
                return None
            self._has_speech = True
            self._start = offset
            for pre_offset, pre in self._preroll:
                self._start = min(self._start, pre_offset)
                self._buffer.append(pre)
                self._buffered += len(pre)
            self._preroll.clear()
            self._preroll_len = 0

        self._buffer.append(chunk)
        self._buffered += len(chunk)
        self._silence = self._silence + len(chunk) if is_silent else 0

        long_line = self._buffered - self._silence >= self._soft_max_samples
        if (
            self._silence >= self._silence_limit
            or self._buffered >= self._max_samples
            or (long_line and self._silence >= self._soft_silence)
        ):
            return self.flush()
        return None

    def peek(self) -> Utterance | None:
        """The speech buffered so far, without ending the utterance."""
        if not self._has_speech or not self._buffer:
            return None
        audio = np.concatenate(self._buffer)
        speech_len = len(audio) - self._silence
        if speech_len <= 0:
            return None
        return Utterance(
            source=self.source,
            start_ms=samples_to_ms(self._start),
            end_ms=samples_to_ms(self._start + speech_len),
            samples=audio[:speech_len],
        )

    def flush(self) -> Utterance | None:
        """Emit whatever speech is buffered (trailing silence trimmed) and start over."""
        if not self._has_speech:
            self._reset()
            return None
        audio = np.concatenate(self._buffer)
        speech_len = len(audio) - self._silence
        start = self._start
        self._reset()
        if speech_len < self._min_samples:
            return None
        audio = audio[:speech_len]
        return Utterance(
            source=self.source,
            start_ms=samples_to_ms(start),
            end_ms=samples_to_ms(start + speech_len),
            samples=audio,
        )

    def discard(self) -> None:
        """Drop buffered audio without emitting (e.g. a timeline jump)."""
        self._reset()
        self._preroll.clear()
        self._preroll_len = 0

    def _remember_preroll(self, offset: int, chunk: Samples) -> None:
        if self._preroll_samples <= 0:
            return
        self._preroll.append((offset, chunk))
        self._preroll_len += len(chunk)
        while (
            self._preroll and self._preroll_len - len(self._preroll[0][1]) >= self._preroll_samples
        ):
            _, old = self._preroll.popleft()
            self._preroll_len -= len(old)
