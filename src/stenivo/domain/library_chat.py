"""Asking across meetings (M12) as the API sees it (pure, no I/O)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from stenivo.domain.chat import ChatRole, QuestionText
from stenivo.domain.enums import MeetingType

MAX_TITLE_CHARS = 200
DEFAULT_THREAD_TITLE = "New conversation"
ThreadTitle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_TITLE_CHARS)
]


class ThreadFilters(BaseModel):
    """Which finished meetings a conversation searches (D24). Days are local dates."""

    model_config = ConfigDict(extra="forbid")

    date_from: date | None = None
    date_to: date | None = None
    meeting_type: MeetingType | None = None

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from must not be after date_to")
        return self


class ThreadCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: ThreadTitle | None = None
    filters: ThreadFilters = ThreadFilters()


class ThreadPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: ThreadTitle | None = None
    filters: ThreadFilters | None = None


class ThreadQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: QuestionText


class ThreadSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    filters: ThreadFilters
    created_at: datetime
    updated_at: datetime


class LibraryCitation(BaseModel):
    """A transcript line an answer rests on, with what the UI needs to link to it."""

    model_config = ConfigDict(extra="forbid")

    meeting_id: str
    segment_id: int
    start_ms: int


class LibrarySource(BaseModel):
    """A meeting an answer cites, in the order it was first cited."""

    model_config = ConfigDict(extra="forbid")

    meeting_id: str
    title: str
    date: datetime


class LibraryMessageView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    role: ChatRole
    text: str
    citations: list[LibraryCitation] = []
    sources: list[LibrarySource] = []
    not_found: bool = False  # no meeting answers the question
    partial: bool = False  # more meetings matched than could be read
    sources_deleted: bool = False  # a cited meeting was deleted since
    created_at: datetime


class ThreadView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thread: ThreadSummary
    messages: list[LibraryMessageView]
    busy: bool = False  # a question is being answered right now
