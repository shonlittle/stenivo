import pytest

from stenivo.transcription.base import ResultSegment, TranscriptionResult
from stenivo.transcription.filters import clean_text


def result(*texts: str, no_speech: float = 0.0, logprob: float = -0.2) -> TranscriptionResult:
    return TranscriptionResult(
        segments=[
            ResultSegment(0, 1, t, no_speech_prob=no_speech, avg_logprob=logprob) for t in texts
        ]
    )


@pytest.mark.parametrize("text", [" you", "Thank you.", "Uh.", "Thanks for watching!", "  "])
def test_stock_phrases_on_short_audio_are_dropped(text: str) -> None:
    assert clean_text(result(text), duration_ms=1200) == ""


def test_stock_phrase_in_a_long_utterance_is_kept() -> None:
    assert clean_text(result("Thank you."), duration_ms=4000) == "Thank you."


@pytest.mark.parametrize("text", ["[Music]", "(applause)", "[BLANK_AUDIO]"])
def test_bracketed_annotations_are_dropped(text: str) -> None:
    assert clean_text(result(text), duration_ms=5000) == ""


def test_low_confidence_no_speech_segments_are_dropped() -> None:
    noisy = ResultSegment(0, 1, " Bye bye now.", no_speech_prob=0.9, avg_logprob=-1.5)
    good = ResultSegment(1, 2, " We ship on Friday.", no_speech_prob=0.1, avg_logprob=-0.3)
    assert clean_text(TranscriptionResult([noisy, good]), 3000) == "We ship on Friday."


def test_high_no_speech_but_confident_text_is_kept() -> None:
    assert clean_text(result("Okay, next item.", no_speech=0.8, logprob=-0.4), 2000) == (
        "Okay, next item."
    )


def test_segments_are_joined() -> None:
    assert clean_text(result(" First part.", " Second part."), 4000) == "First part. Second part."
