"""Prep briefs as the API sees them, and which meetings are related (M16, D37 to D40).

Pure, no I/O. Related meetings are found without AI (D38): a shared
participant (the same email when both have one, else the same full name
ignoring case, accents and punctuation; "Me" never counts) or the same series
(the same title once numbers, dates and times are removed). Only finished
meetings from before this one count, newest first, at most five, within 90
days.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field

from stenivo.domain.action_items import DueGroup, normalise

MAX_RELATED = 5
WINDOW = timedelta(days=90)
ME = "me"
#: A series key this generic says nothing: default titles are "Meeting Dec 3, 2026 9:05 AM".
GENERIC_SERIES = frozenset({"", "meeting"})

_MONTHS = (
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december",
    "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
)  # fmt: skip
_DAYS = (
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "mon", "tue", "tues", "wed", "thu", "thur", "thurs", "fri", "sat", "sun",
)  # fmt: skip
_DROP = frozenset({*_MONTHS, *_DAYS, "am", "pm", "no"})
_HAS_DIGIT = re.compile(r"\d")


@dataclass(frozen=True)
class Person:
    name: str
    email: str | None = None


@dataclass(frozen=True)
class Candidate:
    """A finished meeting that might be related."""

    id: str
    title: str
    when: datetime
    people: Sequence[Person]


@dataclass(frozen=True)
class Match:
    id: str
    title: str
    when: datetime
    reasons: list[str]


def series_key(title: str) -> str:
    """The title without numbers, dates and times: "Weekly sync #12" → "weekly sync"."""
    words = normalise(title).split()
    return " ".join(w for w in words if not _HAS_DIGIT.search(w) and w not in _DROP)


def _email(person: Person) -> str | None:
    email = (person.email or "").strip().casefold()
    return email if "@" in email else None


def same_person(a: Person, b: Person) -> bool:
    """Same email when both have one; otherwise the same normalised full name."""
    name_a, name_b = normalise(a.name), normalise(b.name)
    if ME in (name_a, name_b):
        return False
    email_a, email_b = _email(a), _email(b)
    if email_a and email_b:
        return email_a == email_b
    return bool(name_a) and name_a == name_b


def related(
    *,
    title: str,
    people: Sequence[Person],
    before: datetime,
    candidates: Sequence[Candidate],
    limit: int = MAX_RELATED,
) -> list[Match]:
    """Earlier meetings that share a participant or the series, newest first."""
    series = series_key(title)
    found: list[Match] = []
    for candidate in sorted(candidates, key=lambda c: c.when, reverse=True):
        if not before - WINDOW <= candidate.when < before:
            continue
        reasons: list[str] = []
        for person in people:
            if any(same_person(person, other) for other in candidate.people):
                reason = f"with {person.name.strip()}"
                if reason not in reasons:
                    reasons.append(reason)
        if series not in GENERIC_SERIES and series_key(candidate.title) == series:
            reasons.append("same series")
        if reasons:
            found.append(Match(candidate.id, candidate.title, candidate.when, reasons))
        if len(found) == limit:
            break
    return found


# ----------------------------------------------------------------------------- API models


class RelatedExclusion(BaseModel):
    """Leave a related meeting out of the brief, or bring it back."""

    model_config = ConfigDict(extra="forbid")

    meeting_id: str = Field(min_length=1, max_length=36)
    excluded: bool = True


class RelatedMeeting(BaseModel):
    id: str
    title: str
    when: datetime
    reasons: list[str]  # "with Dana Reyes", "same series"
    excluded: bool = False  # left out by the user


class PrepActionItem(BaseModel):
    note_id: int
    meeting_id: str
    meeting_title: str
    text: str
    owner: str | None
    due_date: date | None
    due_text: str | None
    due_group: DueGroup


class PrepNote(BaseModel):
    note_id: int
    meeting_id: str
    meeting_title: str
    text: str


class PrepPointView(BaseModel):
    text: str
    meeting_ids: list[str]
    note_ids: list[int]


class PrepBriefView(BaseModel):
    points: list[PrepPointView]
    agenda: list[str]
    removed: int  # points dropped because they cited something not in the input
    related_ids: list[str]  # the meetings it was written from
    model: str | None
    created_at: datetime


class PrepState(BaseModel):
    meeting_id: str
    related: list[RelatedMeeting]
    action_items: list[PrepActionItem]  # open, from the included meetings, overdue first
    decisions: list[PrepNote]
    open_questions: list[PrepNote]
    brief: PrepBriefView | None
    stale: bool  # the related meetings changed since the brief was written
    busy: bool  # a brief is being written
    ready: bool  # there is something to write a brief from
    reason: str | None = None  # why it isn't ready
