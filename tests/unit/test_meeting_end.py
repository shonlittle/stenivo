"""The has-the-meeting-ended rule (M17, D46)."""

from __future__ import annotations

import pytest

from stenivo.domain.meeting_end import EndWatch, is_farewell


@pytest.mark.parametrize(
    "text",
    [
        "Okay, bye.",
        "Thanks everyone, bye!",
        "Goodbye",
        "Good bye then",
        "See you next week",
        "Talk soon.",
        "Talk to you later",
        "Take care, Dana",
        "Have a good one",
        "Have a great rest of your day",
        "Thank you all.",
        "Cheers, everyone",
        "BYE BYE",
    ],
)
def test_goodbyes_are_farewells(text: str) -> None:
    assert is_farewell(text)


@pytest.mark.parametrize(
    "text",
    [
        "Goodbyes are hard.",
        "The byte order is wrong",
        "Thanks for the update",
        "Thank you",
        "We should talk about the budget",
        "",
    ],
)
def test_near_misses_are_not(text: str) -> None:
    assert not is_farewell(text)


def test_take_care_matches_as_words_even_mid_sentence() -> None:
    # A known near miss: "take care" inside a sentence counts, but it only
    # asks after a minute of silence, which a working meeting doesn't have.
    assert is_farewell("I'll take care of the invoice")


def test_a_farewell_then_a_minute_of_silence_asks() -> None:
    watch = EndWatch(start=0)
    watch.heard("speech about the plan", 100)
    watch.heard("Thanks everyone, bye", 110)
    assert watch.check(169) is None
    assert watch.check(170) == "farewell"


def test_plain_silence_asks_after_ten_minutes() -> None:
    watch = EndWatch(start=0)
    watch.heard("speech about the plan", 100)
    assert watch.check(699) is None
    assert watch.check(700) == "silence"


def test_nobody_speaking_from_the_start_counts_as_silence() -> None:
    watch = EndWatch(start=30)
    assert watch.check(629) is None
    assert watch.check(630) == "silence"


def test_talk_after_a_farewell_forgets_it() -> None:
    watch = EndWatch(start=0)
    watch.heard("Bye Robin", 100)  # one person leaves, the rest carry on
    watch.heard("so, the budget", 140)
    assert watch.check(200) is None  # the farewell is 40 s before the last speech
    assert watch.check(740) == "silence"


def test_speech_resets_the_silence() -> None:
    watch = EndWatch(start=0)
    watch.heard("first", 100)
    watch.heard("second", 650)
    assert watch.check(700) is None
    assert watch.check(1250) == "silence"


def test_after_asking_it_waits_for_new_speech() -> None:
    watch = EndWatch(start=0)
    watch.heard("bye", 10)
    assert watch.check(70) == "farewell"
    watch.disarm()
    assert watch.check(5000) is None  # one long silence asks once
    watch.heard("are you still there?", 5000)
    assert watch.check(5059) is None
    assert watch.check(5600) == "silence"


def test_blank_lines_are_not_speech() -> None:
    watch = EndWatch(start=0)
    watch.disarm()
    watch.heard("  ", 100)
    assert watch.check(10_000) is None
    assert not watch.spoke


def test_lines_arriving_out_of_order_keep_the_latest_speech() -> None:
    watch = EndWatch(start=0)
    watch.heard("system line", 120)
    watch.heard("mic line", 110)  # transcribed later, ended earlier
    assert watch.last_speech == 120


def test_scaled_timings() -> None:
    watch = EndWatch(start=0, silence_s=6, farewell_silence_s=0.6)
    watch.heard("bye", 1)
    assert watch.check(1.6) == "farewell"
