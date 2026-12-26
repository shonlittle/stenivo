"""Deterministic transcriber for tests, demos and end-to-end runs.

Text says what was heard ("speech 1.8s"), so assertions don't need a model.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence

from stenivo.audio.types import SAMPLE_RATE, Samples
from stenivo.transcription.base import (
    ResultSegment,
    TranscriptionError,
    TranscriptionResult,
    Word,
)


def _describe(samples: Samples) -> str:
    return f"speech {len(samples) / SAMPLE_RATE:.1f}s"


class FakeTranscriber:
    name = "fake"
    is_local = True

    def __init__(
        self,
        *,
        text_fn: Callable[[Samples], str] | None = None,
        latency_s: float = 0.0,
        failures: int = 0,
        term_room: int | None = None,
    ) -> None:
        self._text_fn: Callable[[Samples], str] = text_fn or _describe
        self._latency = latency_s
        self._lock = threading.Lock()
        self.failures_left = failures
        self.calls: list[tuple[int, str | None]] = []
        self.interim_flags: list[bool] = []
        self.terms: list[tuple[str, ...]] = []  # per call
        self._term_room = term_room

    def fit_terms(self, terms: Sequence[str]) -> list[str]:
        return list(terms[: self._term_room])

    def transcribe(
        self,
        samples: Samples,
        *,
        language: str,
        prompt: str | None = None,
        interim: bool = False,
        word_timestamps: bool = False,
        terms: Sequence[str] = (),
    ) -> TranscriptionResult:
        with self._lock:
            self.calls.append((len(samples), prompt))
            self.interim_flags.append(interim)
            self.terms.append(tuple(terms))
            if self.failures_left > 0:
                self.failures_left -= 1
                raise TranscriptionError("fake provider unavailable")
        if self._latency:
            time.sleep(self._latency)
        text = self._text_fn(samples)
        duration = len(samples) / SAMPLE_RATE
        words = _spread_words(text, duration) if word_timestamps else ()
        return TranscriptionResult(
            segments=[ResultSegment(0.0, duration, text, words=words)], language=language
        )


def _spread_words(text: str, duration: float) -> tuple[Word, ...]:
    """Words spaced evenly over the audio: enough for splitting tests."""
    parts = text.split()
    if not parts:
        return ()
    step = duration / len(parts)
    return tuple(
        Word(i * step, (i + 1) * step, ("" if i == 0 else " ") + part)
        for i, part in enumerate(parts)
    )
