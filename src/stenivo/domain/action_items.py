"""Action items across meetings as the API sees them (M14, D30 to D32). Pure, no I/O."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from stenivo.domain.enums import ActionStatus, MeetingStatus, MeetingType, NoteOrigin

SUNDAY = 6


class StatusFilter(StrEnum):
    OPEN = "open"
    DONE = "done"
    CANCELLED = "cancelled"
    ALL = "all"


class DueGroup(StrEnum):
    OVERDUE = "overdue"
    THIS_WEEK = "this_week"  # today up to Sunday
    LATER = "later"
    NO_DATE = "no_date"


class ActionItemQuery(BaseModel):
    """Filters for the Action items page. Days are local dates, like History's."""

    model_config = ConfigDict(extra="forbid")

    status: StatusFilter = StatusFilter.OPEN
    owner: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None
    no_owner: bool = False
    meeting_type: MeetingType | None = None
    date_from: date | None = None
    date_to: date | None = None
    due: DueGroup | None = None
    q: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None
    limit: int = Field(default=100, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    today: date | None = None  # tests pin "today"; the page leaves it to the server

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from must not be after date_to")
        return self


class ActionItemMeeting(BaseModel):
    id: str
    title: str
    meeting_type: MeetingType
    status: MeetingStatus
    date: datetime  # when it started, else when it was created


class ActionItemRepeat(BaseModel):
    """The same task, word for word, in an older meeting (D31)."""

    note_id: int
    status: ActionStatus
    meeting: ActionItemMeeting


class ActionItem(BaseModel):
    id: int
    text: str
    status: ActionStatus
    owner: str | None
    due_text: str | None
    due_date: date | None
    due_group: DueGroup
    origin: NoteOrigin
    locked: bool
    evidence: list[int]
    meeting: ActionItemMeeting
    repeats: list[ActionItemRepeat] = Field(default_factory=list[ActionItemRepeat])


class DueCounts(BaseModel):
    overdue: int = 0
    this_week: int = 0
    later: int = 0
    no_date: int = 0


class ActionItemPage(BaseModel):
    items: list[ActionItem]
    total: int  # after every filter, the due filter included
    counts: DueCounts  # per due group, before the due filter
    limit: int
    offset: int


def due_group(due: date | None, today: date) -> DueGroup:
    if due is None:
        return DueGroup.NO_DATE
    if due < today:
        return DueGroup.OVERDUE
    if due <= today + timedelta(days=SUNDAY - today.weekday()):
        return DueGroup.THIS_WEEK
    return DueGroup.LATER


_NOT_WORD = re.compile(r"[^\w]+", re.UNICODE)


def repeat_key(owner: str | None, text: str) -> tuple[str, str]:
    """Two items are repeats when owner and text match ignoring case,
    accents, punctuation and spacing (D31: exact repeats only, no AI)."""
    return normalise(owner or ""), normalise(text)


def normalise(value: str) -> str:
    """Lower case, accents and punctuation removed, single spaces."""
    decomposed = unicodedata.normalize("NFKD", value)
    folded = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(_NOT_WORD.sub(" ", folded.casefold()).split())
