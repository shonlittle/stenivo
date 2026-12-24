"""Meeting models exchanged between the API and storage."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from stenivo.domain.calendar import CalendarLink, is_video_link
from stenivo.domain.enums import MeetingStatus, MeetingType, RecordingMode

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
OptionalText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]


def _recordable(mode: RecordingMode) -> RecordingMode:
    if mode is RecordingMode.IMPORTED:
        raise ValueError("import a file to make an imported meeting")
    return mode


LiveMode = Annotated[RecordingMode, AfterValidator(_recordable)]

MAX_PARTICIPANTS = 100
MAX_MANUAL_NOTES_CHARS = 200_000


class _Model(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")


class ParticipantIn(_Model):
    display_name: Name
    email: OptionalText | None = None
    role: OptionalText | None = None


class Participant(ParticipantIn):
    id: int


class ParticipantEdit(ParticipantIn):
    """A participant in an edit: ``id`` keeps an existing one (and its speaker links)."""

    id: int | None = None


class MeetingCreate(_Model):
    title: Title | None = None  # server generates a dated default
    meeting_type: MeetingType = MeetingType.GENERAL
    mode: LiveMode = RecordingMode.VIRTUAL
    template_id: str | None = None  # default: the type's built-in (D27)
    language: Annotated[str, StringConstraints(pattern=r"^[a-z]{2,3}(-[A-Z]{2})?$")] = "en"
    participants: list[ParticipantIn] = Field(default=[], max_length=MAX_PARTICIPANTS)
    # The calendar event picked on New meeting (M19); title and people come above.
    event: CalendarLink | None = None

    @model_validator(mode="after")
    def _check_event(self) -> MeetingCreate:
        if self.event is not None:
            if self.event.end <= self.event.start:
                raise ValueError("event must end after it starts")
            if self.event.join_url is not None and not is_video_link(self.event.join_url):
                raise ValueError("join_url must be a Zoom, Google Meet, Teams or Webex https link")
        return self


class MeetingUpdate(_Model):
    """Fields a user may edit. Status changes go through the session controller."""

    title: Title | None = None
    meeting_type: MeetingType | None = None
    mode: LiveMode | None = None
    template_id: str | None = None
    participants: list[ParticipantEdit] | None = Field(default=None, max_length=MAX_PARTICIPANTS)


class MeetingListItem(_Model):
    id: str
    title: str
    meeting_type: MeetingType
    mode: RecordingMode
    status: MeetingStatus
    created_at: datetime
    started_at: datetime | None
    ended_at: datetime | None
    duration_ms: int
    participants: list[str]
    summary_preview: str | None


class MeetingCounts(_Model):
    transcript_segments: int = 0
    notes: int = 0
    action_items: int = 0


class MeetingDetail(_Model):
    id: str
    title: str
    meeting_type: MeetingType
    mode: RecordingMode
    status: MeetingStatus
    template_id: str | None
    template_name: str  # of the snapshot once recording started, else the current template
    template_locked: bool  # recording started: the notes use a frozen copy (D28)
    language: str
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    ended_at: datetime | None
    duration_ms: int
    participants: list[Participant]
    summary_preview: str | None
    manual_notes: str
    transcription_provider: str | None
    llm_provider: str | None
    used_external_processing: bool
    # M17: "auto" when Stenivo stopped it because nobody answered; None before M17.
    stop_reason: Literal["user", "auto"] | None = None
    last_speech_at: datetime | None = None
    # M19: the calendar event it was made from (None otherwise).
    calendar_event_id: str | None = None
    scheduled_start: datetime | None = None
    scheduled_end: datetime | None = None
    join_url: str | None = None
    counts: MeetingCounts


class SortField(StrEnum):
    RELEVANCE = "relevance"  # only meaningful with a search query
    CREATED_AT = "created_at"
    STARTED_AT = "started_at"
    TITLE = "title"
    DURATION = "duration"


class SortOrder(StrEnum):
    ASC = "asc"
    DESC = "desc"


class MeetingQuery(_Model):
    q: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None
    meeting_type: MeetingType | None = None
    status: MeetingStatus | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None
    topic_id: int | None = None  # meetings tagged with this topic (M18)
    sort: SortField | None = None  # default: relevance with q, else created_at
    order: SortOrder = SortOrder.DESC
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)


class MeetingPage(_Model):
    items: list[MeetingListItem]
    total: int
    limit: int
    offset: int


class ManualNotesUpdate(_Model):
    body_md: str = Field(max_length=MAX_MANUAL_NOTES_CHARS)


class TranscriptSegmentOut(_Model):
    id: int
    source: str
    speaker_label: str
    start_ms: int
    end_ms: int
    text: str
    edited: bool
    speaker_name: str | None = None  # the participant the user matched to this label


class TranscriptPage(_Model):
    items: list[TranscriptSegmentOut]
    next_after_id: int | None


SpeakerSource = Annotated[str, StringConstraints(pattern=r"^(mic|system)$")]
SpeakerLabel = Annotated[str, StringConstraints(min_length=1, max_length=64)]


class Speaker(_Model):
    """A speaker label heard in the transcript and who the user says it is."""

    source: str
    speaker_label: str
    segments: int
    participant_id: int | None


class SpeakerAssignmentIn(_Model):
    source: SpeakerSource
    speaker_label: SpeakerLabel
    participant_id: int | None  # null clears the match


class SpeakersUpdate(_Model):
    assignments: list[SpeakerAssignmentIn] = Field(max_length=200)


class SpeakerMerge(_Model):
    """Two labels are the same person: ``from_label``'s lines become ``into_label``'s."""

    source: SpeakerSource
    from_label: SpeakerLabel
    into_label: SpeakerLabel
