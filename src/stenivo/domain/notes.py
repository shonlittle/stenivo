"""AI notes as the API and the notes engine see them (pure, no I/O)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from stenivo.domain.enums import ActionStatus, NoteKind, NoteOrigin

NoteText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]

NotesState = Literal["idle", "waiting", "running", "error", "disabled"]


class NoteItemView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    kind: NoteKind
    text: str
    origin: NoteOrigin
    status: ActionStatus | None = None  # action items only
    owner: str | None = None
    due_text: str | None = None
    due_date: date | None = None  # read from due_text (D32) or set by the user
    resolution: str | None = None
    locked: bool = False  # edited by the user: the AI leaves it alone
    deleted: bool = False  # tombstone: the AI must not bring it back
    evidence: list[int] = Field(default_factory=list[int])  # transcript segment ids
    revision: int = 1


class NotesStatus(BaseModel):
    state: NotesState = "idle"
    message: str | None = None
    last_run_at: datetime | None = None


class NotesUsage(BaseModel):
    calls: int = 0
    failed_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    last_call_input_tokens: int = 0
    last_call_output_tokens: int = 0


class FinalSummaryView(BaseModel):
    """The executive summary written once the meeting ended."""

    text: str
    created_at: datetime
    model: str | None = None


class NotesView(BaseModel):
    meeting_id: str
    items: list[NoteItemView]  # deleted items are never included
    rolling_summary: str = ""
    revision: int = 0
    status: NotesStatus = Field(default_factory=NotesStatus)
    usage: NotesUsage = Field(default_factory=NotesUsage)
    final_summary: FinalSummaryView | None = None  # set when post-meeting processing ran


class NoteCreate(BaseModel):
    """A note the user adds by hand (always locked)."""

    model_config = ConfigDict(extra="forbid")

    kind: NoteKind
    text: NoteText
    owner: ShortText | None = None
    due_text: ShortText | None = None
    due_date: date | None = None  # left out: read from due_text


class NotePatch(BaseModel):
    """A user edit. Any edit locks the item against AI changes."""

    model_config = ConfigDict(extra="forbid")

    text: NoteText | None = None
    owner: ShortText | None = None
    due_text: ShortText | None = None
    due_date: date | None = None  # null clears; left out: re-read from a new due_text
    status: ActionStatus | None = None
    resolution: ShortText | None = None
