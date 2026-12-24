"""Importing a recording (M24): API models."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from stenivo.domain.enums import MeetingType
from stenivo.domain.meeting import MAX_PARTICIPANTS, ParticipantIn, Title

MAX_BYTES = 2 * 1024**3

# waiting: a meeting is being recorded, which comes first (D72).
ImportState = Literal["running", "waiting", "failed"]


class UploadedFile(BaseModel):
    """A file received and checked, not yet a meeting."""

    upload_id: str
    title: str = Field(description="From the file name")
    recorded_at: datetime | None = Field(description="From the file itself, if it says")
    duration_ms: int
    notice: str | None = Field(default=None, description="E.g. only part of it could be read")


class ImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    upload_id: str = Field(max_length=64)
    title: Title
    recorded_at: AwareDatetime
    meeting_type: MeetingType = MeetingType.GENERAL
    template_id: str | None = None
    participants: list[ParticipantIn] = Field(default=[], max_length=MAX_PARTICIPANTS)
    # How many people talk, if the user says (helps voice separation).
    expected_speakers: int | None = Field(default=None, ge=1, le=10)


class ImportView(BaseModel):
    state: ImportState
    position_ms: int
    duration_ms: int
    seconds_left: float | None = Field(default=None, description="Estimate; None until known")
    message: str | None = None  # why it failed, or something to know


class ActiveImport(BaseModel):
    meeting_id: str
    progress: ImportView
