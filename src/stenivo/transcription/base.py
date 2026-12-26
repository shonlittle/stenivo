"""Transcriber contract and transcript events.

Phase 1 providers are *batch* transcribers: they get one utterance (or the
in-progress part of one, for interim text) and return text. A streaming
provider (cloud, M3b) will sit behind the same service with its own adapter.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

from pydantic import BaseModel

from stenivo.audio.types import Samples


class TranscriptionError(RuntimeError):
    """A transcription attempt failed; the service retries with backoff."""


class ModelNotReadyError(TranscriptionError):
    """The local model is not downloaded or not loaded yet."""


@dataclass(frozen=True)
class Word:
    """One word with its time inside the utterance (seconds from its start)."""

    start_s: float
    end_s: float
    text: str  # may carry its leading space, as Whisper returns it


@dataclass(frozen=True)
class ResultSegment:
    start_s: float
    end_s: float
    text: str
    no_speech_prob: float = 0.0
    avg_logprob: float = 0.0
    words: tuple[Word, ...] = ()  # only when word timestamps were asked for


@dataclass(frozen=True)
class TranscriptionResult:
    segments: list[ResultSegment] = field(default_factory=list[ResultSegment])
    language: str | None = None

    @property
    def text(self) -> str:
        return " ".join(s.text.strip() for s in self.segments if s.text.strip())


class Transcriber(Protocol):
    name: str
    is_local: bool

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
        """Blocking; the service calls it on a worker thread, one call at a time.

        ``interim`` marks a live line that will be replaced by a final one, so
        a provider may trade accuracy for speed there. ``word_timestamps``
        asks for per-word times (used to split a line between speakers); a
        provider without them may return segments only. ``terms`` are names
        and terms likely to be said, as spelling hints (M25).
        """
        ...

    def fit_terms(self, terms: Sequence[str]) -> list[str]:
        """The terms this provider has room for, earlier ones first."""
        ...


# --------------------------------------------------------------- events
# Published by the transcription service; the session layer forwards them
# to the UI over WebSocket (M4).


class TranscriptInterim(BaseModel):
    type: Literal["transcript.interim"] = "transcript.interim"
    source: str
    speaker_label: str
    start_ms: int
    end_ms: int
    text: str


class TranscriptFinal(BaseModel):
    type: Literal["transcript.final"] = "transcript.final"
    segment_id: int
    source: str
    speaker_label: str
    start_ms: int
    end_ms: int
    text: str


class TranscriptGap(BaseModel):
    """Audio that could not be transcribed (provider down too long)."""

    type: Literal["transcript.gap"] = "transcript.gap"
    segment_id: int
    source: str
    start_ms: int
    end_ms: int


class TranscriptionStatus(BaseModel):
    type: Literal["transcription.status"] = "transcription.status"
    state: Literal["ok", "degraded"]
    message: str | None = None
    backlog_seconds: float = 0.0


TranscriptEvent = TranscriptInterim | TranscriptFinal | TranscriptGap | TranscriptionStatus
