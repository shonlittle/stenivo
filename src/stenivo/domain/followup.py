"""Follow-up drafts as the API sees them (M15, D33 to D36). Pure, no I/O."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

MAX_INSTRUCTION = 300
MAX_SUBJECT = 200
MAX_BODY = 20_000

Instruction = Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_INSTRUCTION)]


class FollowupRequest(BaseModel):
    """Write (or rewrite) the draft. ``replace`` must be set to overwrite an edited one."""

    model_config = ConfigDict(extra="forbid")

    instruction: Instruction | None = None
    replace: bool = False


class FollowupUpdate(BaseModel):
    """The user's own edit of the draft."""

    model_config = ConfigDict(extra="forbid")

    subject: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_SUBJECT)
    ]
    body: Annotated[str, StringConstraints(min_length=1, max_length=MAX_BODY)]


class FollowupView(BaseModel):
    subject: str
    body: str
    instruction: str | None
    edited: bool  # changed by the user since it was written
    unknown_names: list[str]  # named in the draft, but not a participant or a note's owner
    model: str | None
    created_at: datetime
    updated_at: datetime


class FollowupState(BaseModel):
    meeting_id: str
    draft: FollowupView | None
    busy: bool  # a draft is being written
    ready: bool  # the meeting has finished and has notes or a summary
    reason: str | None = None  # why it isn't ready
    recipients: list[str] = Field(default_factory=list[str])  # participants' email addresses
