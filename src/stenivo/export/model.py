"""The export document. JSON exports are this model, dumped as is.

``SCHEMA_VERSION`` changes only on a breaking change; the JSON Schema is
committed at ``schemas/meeting-export.v1.json`` and a test keeps it in sync.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from stenivo.domain.enums import ActionStatus, MeetingStatus, MeetingType, NoteKind, NoteOrigin

SCHEMA_VERSION: Literal["1"] = "1"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExportParticipant(_Model):
    name: str
    email: str | None = None
    role: str | None = None


class ExportMeeting(_Model):
    id: str
    title: str
    meeting_type: MeetingType
    mode: str
    status: MeetingStatus
    language: str
    created_at: datetime
    started_at: datetime | None
    ended_at: datetime | None
    duration_ms: int
    participants: list[ExportParticipant]
    transcription_provider: str | None
    llm_provider: str | None
    used_external_processing: bool


class ExportSection(_Model):
    kind: NoteKind
    title: str


class ExportSummary(_Model):
    kind: Literal["final", "rolling"] = Field(
        description="final: written after the meeting; rolling: the running summary"
    )
    text: str
    model: str | None = None


class ExportNote(_Model):
    id: int
    kind: NoteKind
    text: str
    origin: NoteOrigin
    status: ActionStatus | None = None
    owner: str | None = None
    due_text: str | None = None
    resolution: str | None = None
    evidence: list[int] = Field(description="Ids of the transcript segments that support it")


class ExportSegment(_Model):
    id: int
    start_ms: int
    end_ms: int
    source: str
    speaker: str
    text: str
    edited: bool = False


class MeetingExport(_Model):
    schema_version: Literal["1"] = SCHEMA_VERSION
    generator: Literal["stenivo"] = "stenivo"
    exported_at: datetime
    meeting: ExportMeeting
    summary: ExportSummary | None
    sections: list[ExportSection] = Field(description="Note sections in display order")
    notes: list[ExportNote]
    manual_notes: str = Field(description="The user's own notes, verbatim (Markdown)")
    transcript: list[ExportSegment]


def json_schema() -> dict[str, object]:
    schema = MeetingExport.model_json_schema(mode="serialization")
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = "https://stenivo.local/schemas/meeting-export.v1.json"
    return schema
