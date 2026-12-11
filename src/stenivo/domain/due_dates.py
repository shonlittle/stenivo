"""Turn an action item's spoken deadline into a date (M14, D32). Pure, no I/O.

``due_text`` is copied from the transcript ("by Friday", "end of next week",
"18 Dec"). ``parse`` reads it relative to the day the meeting took place and
returns a date only when there is exactly one sensible reading; anything
vague ("soon", "next month") or ambiguous ("next Friday", "12/01", "Friday"
said on a Friday) gives ``None`` and the item keeps its text alone.

Weeks start on Monday; "end of the week" means Friday.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta

_WEEKDAYS = {
    "monday": 0,
    "mon": 0,
    "tuesday": 1,
    "tue": 1,
    "tues": 1,
    "wednesday": 2,
    "wed": 2,
    "thursday": 3,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "friday": 4,
    "fri": 4,
    "saturday": 5,
    "sunday": 6,
}
_MONTH_NAMES = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]
# English names, not ``calendar.month_name``: that one follows the process locale.
_MONTHS = (
    {name: i for i, name in enumerate(_MONTH_NAMES, 1)}
    | {name[:3]: i for i, name in enumerate(_MONTH_NAMES, 1)}
    | {"sept": 9}
)
_NUMBERS = {
    "a": 1,
    "an": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}

_WD = "|".join(sorted(_WEEKDAYS, key=len, reverse=True))
_MON = "|".join(sorted(_MONTHS, key=len, reverse=True))
_NUM = "|".join(_NUMBERS)
_ORD = r"(?:st|nd|rd|th)?"
_YEAR = r"(?:,?\s+(\d{4}))?"
FRIDAY = 4
SUNDAY = 6
#: A month and day without a year may roll over into next year up to this far ahead.
MAX_ROLLOVER = timedelta(days=183)


def meeting_day(when: datetime) -> date:
    """The local calendar day a meeting took place (the server runs on the user's Mac)."""
    return when.astimezone().date()


def parse(text: str | None, ref: date) -> date | None:
    """The single date ``text`` names, read on day ``ref``; ``None`` when unsure."""
    if not text:
        return None
    work = " " + " ".join(text.lower().replace("\u2019", "'").split()) + " "
    found: set[date | None] = set()
    for pattern, read in _RULES:
        for match in pattern.finditer(work):
            found.add(read(match, ref))
        work = pattern.sub(lambda m: " " * len(m.group(0)), work)
    found_dates = {d for d in found if d is not None}
    if None in found or len(found_dates) != 1:
        return None  # nothing found, something unreadable, or readings that disagree
    return found_dates.pop()


# ---------------------------------------------------------------- readers


def _iso(match: re.Match[str], _ref: date) -> date | None:
    return _safe_date(int(match[1]), int(match[2]), int(match[3]))


def _day_month(match: re.Match[str], ref: date) -> date | None:
    return _month_day(int(match[1]), _MONTHS[match[2]], match[3], ref)


def _month_day_text(match: re.Match[str], ref: date) -> date | None:
    return _month_day(int(match[2]), _MONTHS[match[1]], match[3], ref)


def _month_day(day: int, month: int, year: str | None, ref: date) -> date | None:
    if year:
        return _safe_date(int(year), month, day)
    this_year = _safe_date(ref.year, month, day)
    if this_year is not None and this_year >= ref:
        return this_year
    next_year = _safe_date(ref.year + 1, month, day)
    if next_year is not None and next_year - ref <= MAX_ROLLOVER:
        return next_year
    return None  # a date long past, or a day that doesn't exist


def _ordinal(match: re.Match[str], ref: date) -> date | None:
    day = int(match[1])
    this_month = _safe_date(ref.year, ref.month, day)
    if this_month is None:
        return None  # "the 31st" in November: which month was meant?
    if this_month >= ref:
        return this_month
    year, month = (ref.year + 1, 1) if ref.month == 12 else (ref.year, ref.month + 1)
    return _safe_date(year, month, day)


def _next_weekday(_match: re.Match[str], _ref: date) -> date | None:
    return None  # "next Friday": the coming one or the one after? Ambiguous.


def _this_weekday(match: re.Match[str], ref: date) -> date | None:
    ahead = (_WEEKDAYS[match[1]] - ref.weekday()) % 7
    return ref + timedelta(days=ahead)


def _weekday(match: re.Match[str], ref: date) -> date | None:
    ahead = (_WEEKDAYS[match[1]] - ref.weekday()) % 7
    return None if ahead == 0 else ref + timedelta(days=ahead)


def _today(_match: re.Match[str], ref: date) -> date | None:
    return ref


def _tomorrow(_match: re.Match[str], ref: date) -> date | None:
    return ref + timedelta(days=1)


def _end_of_this_week(_match: re.Match[str], ref: date) -> date | None:
    if ref.weekday() > FRIDAY:
        return None  # said at the weekend: this week's Friday has passed
    return ref + timedelta(days=FRIDAY - ref.weekday())


def _end_of_next_week(_match: re.Match[str], ref: date) -> date | None:
    return ref + timedelta(days=7 + FRIDAY - ref.weekday())


def _end_of_month(_match: re.Match[str], ref: date) -> date | None:
    return date(ref.year, ref.month, calendar.monthrange(ref.year, ref.month)[1])


def _in_days(match: re.Match[str], ref: date) -> date | None:
    count = _count(match[1])
    return ref + timedelta(days=count * (7 if match[2].startswith("week") else 1))


def _count(word: str) -> int:
    return int(word) if word.isdigit() else _NUMBERS[word]


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


Reader = Callable[[re.Match[str], date], date | None]


def _rule(pattern: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![\w-]){pattern}(?![\w-])")


# Longest, most specific phrases first: each match is blanked out before the
# next rule runs, so "the 18th of December" is read once, as a month and day.
_RULES: list[tuple[re.Pattern[str], Reader]] = [
    (_rule(r"(\d{4})-(\d{2})-(\d{2})"), _iso),
    (_rule(rf"(\d{{1,2}}){_ORD}(?:\s+of)?\s+({_MON})\.?{_YEAR}"), _day_month),
    (_rule(rf"({_MON})\.?\s+(\d{{1,2}}){_ORD}{_YEAR}"), _month_day_text),
    (_rule(r"the\s+(\d{1,2})(?:st|nd|rd|th)"), _ordinal),
    (_rule(r"(?:the\s+)?end\s+of\s+(?:the\s+)?next\s+week|next\s+week"), _end_of_next_week),
    (
        _rule(r"(?:the\s+)?end\s+of\s+(?:the\s+|this\s+)?week|eow|this\s+week"),
        _end_of_this_week,
    ),
    (_rule(r"(?:the\s+)?end\s+of\s+(?:the\s+|this\s+)?month|eom"), _end_of_month),
    (_rule(rf"next\s+({_WD})\.?"), _next_weekday),
    (_rule(rf"this\s+(?:coming\s+)?({_WD})\.?"), _this_weekday),
    (_rule(rf"({_WD})\.?"), _weekday),
    (_rule(r"today|tonight|eod|end\s+of\s+(?:the\s+)?day"), _today),
    (_rule(r"tomorrow"), _tomorrow),
    (_rule(rf"in\s+(\d{{1,3}}|{_NUM})\s+(days?|weeks?)"), _in_days),
]
