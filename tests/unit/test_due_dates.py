"""The due-date reader (M14, D32): one date only when the words allow one."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from stenivo.domain.due_dates import meeting_day, parse

WED = date(2026, 12, 9)  # Wednesday 9 December 2026


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # weekdays: the next one after the meeting day
        ("Friday", date(2026, 12, 11)),
        ("by Friday", date(2026, 12, 11)),
        ("by fri.", date(2026, 12, 11)),
        ("Monday", date(2026, 12, 14)),
        ("this Friday", date(2026, 12, 11)),
        ("this coming Tuesday", date(2026, 12, 15)),
        ("this Wednesday", WED),
        # relative days and weeks
        ("today", WED),
        ("end of day", WED),
        ("EOD", WED),
        ("tomorrow", date(2026, 12, 10)),
        ("end of the week", date(2026, 12, 11)),
        ("this week", date(2026, 12, 11)),
        ("next week", date(2026, 12, 18)),
        ("by the end of next week", date(2026, 12, 18)),
        ("end of the month", date(2026, 12, 31)),
        ("in 3 days", date(2026, 12, 12)),
        ("in two weeks", date(2026, 12, 23)),
        ("in a week", date(2026, 12, 16)),
        # calendar dates
        ("18 Dec", date(2026, 12, 18)),
        ("by December 18th", date(2026, 12, 18)),
        ("the 18th of December", date(2026, 12, 18)),
        ("Dec. 18, 2027", date(2027, 12, 18)),
        ("by the 18th", date(2026, 12, 18)),
        ("by the 5th", date(2027, 1, 5)),  # already past this month: next month
        ("January 8", date(2027, 1, 8)),  # rolls into next year
        ("2026-12-21", date(2026, 12, 21)),
        ("Friday 11 December", date(2026, 12, 11)),  # both say the same day
        ("9 December", WED),
    ],
)
def test_reads_a_single_date(text: str, expected: date) -> None:
    assert parse(text, WED) == expected


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "soon",
        "ASAP",
        "next month",
        "by December",
        "next Friday",  # the coming one or the one after?
        "Wednesday",  # said on a Wednesday: today or in a week?
        "12/18",  # month/day or day/month?
        "Friday 18 December",  # the two disagree
        "Friday or Monday",
        "30 February",
        "1 August",  # long past, and too far ahead to mean next year
    ],
)
def test_vague_or_ambiguous_gives_no_date(text: str | None) -> None:
    assert parse(text, WED) is None


def test_end_of_week_at_the_weekend_is_unknown() -> None:
    assert parse("end of the week", date(2026, 12, 12)) is None


def test_ordinal_skips_months_without_that_day() -> None:
    assert parse("the 31st", date(2026, 11, 20)) is None  # 31 November doesn't exist
    assert parse("the 31st", date(2026, 12, 20)) == date(2026, 12, 31)


def test_words_inside_other_words_are_ignored() -> None:
    assert parse("Friedman's review", WED) is None
    assert parse("weekday schedule", WED) is None


def test_meeting_day_is_the_local_day() -> None:
    when = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    assert meeting_day(when) == when.astimezone().date()
