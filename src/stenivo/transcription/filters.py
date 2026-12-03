"""Dropping text Whisper invents from silence and noise.

From the Interview Assistant: short stock phrases ("you", "uh", "thank
you") appear on near-silent audio. Whisper's own per-segment confidence
(no-speech probability with a low log-probability) catches the rest.
"""

from __future__ import annotations

import re

from stenivo.transcription.base import ResultSegment, TranscriptionResult

# Normalized (lowercase, no punctuation) phrases Whisper emits for silence/noise.
STOCK_PHRASES = frozenset(
    {
        "you",
        "yeah",
        "uh",
        "um",
        "ah",
        "oh",
        "hmm",
        "mm",
        "the",
        "a",
        "i",
        "so",
        "bye",
        "thank you",
        "thanks",
        "thank you very much",
        "thanks for watching",
        "thank you for watching",
        "please subscribe",
        "subtitles by the amaraorg community",
        "music",
        "applause",
        "silence",
    }
)

NO_SPEECH_PROB = 0.6
LOW_LOGPROB = -1.0
STOCK_PHRASE_MAX_MS = 2500


def _normalize(text: str) -> str:
    return re.sub(r"[^\w\s]", "", text.lower()).strip()


def _segment_is_noise(segment: ResultSegment) -> bool:
    if not segment.text.strip():
        return True
    return segment.no_speech_prob > NO_SPEECH_PROB and segment.avg_logprob < LOW_LOGPROB


def clean_text(result: TranscriptionResult, duration_ms: int) -> str:
    """Text worth keeping from a result, or "" if it is all noise."""
    kept = [s.text.strip() for s in result.segments if not _segment_is_noise(s)]
    text = " ".join(kept).strip()
    normalized = _normalize(text)
    if not normalized:
        return ""
    # Bracketed annotations like "[Music]" or "(applause)".
    if re.fullmatch(r"[\[(].*[\])]", text):
        return ""
    if normalized in STOCK_PHRASES and duration_ms <= STOCK_PHRASE_MAX_MS:
        return ""
    return text
