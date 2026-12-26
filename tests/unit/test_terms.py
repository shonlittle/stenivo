"""Names and terms: cleaning, fitting and what reaches Whisper (M25)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from stenivo.domain.terms import (
    MAX_TERM_CHARS,
    MAX_TERMS,
    clean_terms,
    fit_terms,
    join_terms,
    meeting_terms,
)
from stenivo.domain.user_settings import UserSettings
from stenivo.transcription.whisper import (
    TERM_TOKENS,
    WHISPER_MAX_TOKENS,
    WHISPER_PROMPT_TOKENS,
    WhisperTranscriber,
)

WHISPER_WINDOW = 448
MARKERS = 5  # "previous text" marker, start, language, task, timestamps


def test_cleaning_keeps_the_first_spelling_and_one_line_per_term() -> None:
    assert clean_terms(["  Zentrix \n Cloud", "", "zentrix cloud", "Q\x00uorvia", " \t"]) == [
        "Zentrix Cloud",
        "Q uorvia",
    ]


def test_settings_clean_and_limit_the_list() -> None:
    assert UserSettings(terms=[" Quorvia ", "quorvia", ""]).terms == ["Quorvia"]
    assert len(UserSettings(terms=[f"t{i}" for i in range(MAX_TERMS)]).terms) == MAX_TERMS
    with pytest.raises(ValidationError, match="at most 40"):
        UserSettings(terms=[f"t{i}" for i in range(MAX_TERMS + 1)])
    with pytest.raises(ValidationError, match="at most 60"):
        UserSettings(terms=["x" * (MAX_TERM_CHARS + 1)])


def test_participants_come_first_and_email_addresses_are_left_out() -> None:
    people = ["Aoife Byrne", "guest@example.com", "x" * 100]
    assert meeting_terms(people, ["Quorvia", "aoife byrne"]) == ["Aoife Byrne", "Quorvia"]


def test_a_long_term_does_not_keep_shorter_ones_out() -> None:
    assert fit_terms(["ab", "x" * 50, "cd"], len, 10) == ["ab", "cd"]


@given(st.lists(st.text(min_size=1, max_size=30), max_size=60), st.integers(0, 200))
def test_fitted_terms_never_exceed_the_room_and_keep_their_order(
    terms: list[str], room: int
) -> None:
    kept = fit_terms(terms, len, room)
    assert not kept or len(join_terms(kept)) <= room
    remaining = iter(terms)
    assert all(term in remaining for term in kept)


class _Model:
    """Records the options; its tokenizer makes one token per character."""

    def __init__(self) -> None:
        self.kwargs: dict[str, Any] = {}
        self.hf_tokenizer = SimpleNamespace(
            encode=lambda text, add_special_tokens: SimpleNamespace(ids=[ord(c) for c in text])
        )

    def transcribe(self, samples: Any, **kwargs: Any) -> tuple[list[Any], Any]:
        self.kwargs = kwargs
        return [], SimpleNamespace(language="en")


def _transcriber() -> tuple[WhisperTranscriber, _Model]:
    model = _Model()
    return WhisperTranscriber(cast(Any, SimpleNamespace(model=model))), model


SECOND = np.zeros(16_000, dtype=np.float32)


def test_without_terms_whisper_is_called_as_before() -> None:
    transcriber, model = _transcriber()
    transcriber.transcribe(SECOND, language="en", prompt="earlier words")
    assert model.kwargs["initial_prompt"] == "earlier words"
    assert "hotwords" not in model.kwargs


def test_terms_reach_whisper_next_to_the_previous_text() -> None:
    transcriber, model = _transcriber()
    for interim in (False, True):
        transcriber.transcribe(
            SECOND, language="en", prompt="earlier", interim=interim, terms=("Aoife", "Quorvia")
        )
        assert model.kwargs["hotwords"] == "Aoife, Quorvia"
        assert "".join(map(chr, model.kwargs["initial_prompt"])) == " earlier"
    transcriber.transcribe(SECOND, language="en", terms=("Aoife",))
    assert model.kwargs["initial_prompt"] is None


@given(st.lists(st.text(min_size=1, max_size=60), max_size=60), st.text(max_size=600))
def test_a_full_list_and_long_context_always_fit_whispers_window(
    terms: list[str], prompt: str
) -> None:
    transcriber, model = _transcriber()
    kept = transcriber.fit_terms(terms)
    transcriber.transcribe(
        np.zeros(16_000 * 45, np.float32), language="en", prompt=prompt, terms=kept
    )
    if not kept:
        return
    words = len(" " + model.kwargs["hotwords"].strip())
    previous = len(model.kwargs["initial_prompt"] or [])
    assert words <= TERM_TOKENS
    assert words + previous <= WHISPER_PROMPT_TOKENS
    assert words + previous + MARKERS + model.kwargs["max_new_tokens"] <= WHISPER_WINDOW


def test_even_unfitted_terms_leave_the_previous_text_out_rather_than_overflow() -> None:
    transcriber, model = _transcriber()
    transcriber.transcribe(SECOND, language="en", prompt="earlier", terms=("x" * 400,))
    assert model.kwargs["initial_prompt"] is None
    assert WHISPER_PROMPT_TOKENS + MARKERS + WHISPER_MAX_TOKENS <= WHISPER_WINDOW
