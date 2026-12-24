"""SQLAlchemy ORM schema (ARCHITECTURE §9).

Full-text tables (``transcript_fts``, ``meeting_fts``) are SQLite FTS5 virtual
tables created by migrations only; they are not mapped here.

Every child table cascades on meeting deletion so deleting a meeting removes
all of its data. ``PRAGMA foreign_keys=ON`` is set per connection in db.py.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Dialect,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


FTS_TABLES = ("transcript_fts", "meeting_fts")


def include_object(
    obj: object, name: str | None, type_: str, reflected: bool, compare_to: object
) -> bool:
    """Alembic filter: FTS5 virtual tables (and their shadow tables) are hand-written."""
    return not (type_ == "table" and name is not None and name.startswith(FTS_TABLES))


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator[datetime]):
    """Stores naive UTC; always returns timezone-aware UTC datetimes."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime; use timezone-aware UTC")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return None if value is None else value.replace(tzinfo=UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


def _meeting_fk() -> ForeignKey:
    return ForeignKey("meetings.id", ondelete="CASCADE")


class Template(Base):
    __tablename__ = "templates"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    definition_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    is_builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class Meeting(Base):
    __tablename__ = "meetings"
    __table_args__ = (
        Index(None, "created_at"),
        Index(None, "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    meeting_type: Mapped[str] = mapped_column(String(32))
    mode: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32))
    template_id: Mapped[str | None] = mapped_column(
        ForeignKey("templates.id", ondelete="SET NULL"), nullable=True
    )
    # The template the notes were written with, frozen when recording starts (D28).
    template_snapshot_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    language: Mapped[str] = mapped_column(String(16), default="en")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    summary_preview: Mapped[str | None] = mapped_column(Text, nullable=True)
    transcription_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    llm_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    used_external_processing: Mapped[bool] = mapped_column(Boolean, default=False)
    # How recording ended (M17): "user" (Stop) or "auto" (nobody answered); NULL before M17.
    stop_reason: Mapped[str | None] = mapped_column(String(16), nullable=True)
    last_speech_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    # The calendar event it was made from (M19, D51): its id, times and video link only.
    calendar_event_id: Mapped[str | None] = mapped_column(String(300), nullable=True)
    scheduled_start: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    scheduled_end: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    join_url: Mapped[str | None] = mapped_column(String(2000), nullable=True)

    participants: Mapped[list[Participant]] = relationship(
        back_populates="meeting",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Participant.position",
        lazy="selectin",
    )
    manual_notes: Mapped[ManualNotes | None] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, lazy="selectin"
    )


class RecordingSpan(Base):
    """One continuous recording run; pause time is subtracted, recovery adds a span."""

    __tablename__ = "recording_spans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    meeting_id: Mapped[str] = mapped_column(_meeting_fk(), index=True)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    paused_ms: Mapped[int] = mapped_column(Integer, default=0)


class Participant(Base):
    __tablename__ = "participants"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    meeting_id: Mapped[str] = mapped_column(_meeting_fk(), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    display_name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    role: Mapped[str | None] = mapped_column(String(200), nullable=True)

    meeting: Mapped[Meeting] = relationship(back_populates="participants")


class SpeakerAssignment(Base):
    """User-confirmed mapping from a generic speaker label to a participant."""

    __tablename__ = "speaker_assignments"

    meeting_id: Mapped[str] = mapped_column(_meeting_fk(), primary_key=True)
    source: Mapped[str] = mapped_column(String(16), primary_key=True)
    speaker_label: Mapped[str] = mapped_column(String(64), primary_key=True)
    participant_id: Mapped[int | None] = mapped_column(
        ForeignKey("participants.id", ondelete="SET NULL"), nullable=True
    )


class TranscriptSegment(Base):
    __tablename__ = "transcript_segments"
    __table_args__ = (Index(None, "meeting_id", "start_ms"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    meeting_id: Mapped[str] = mapped_column(_meeting_fk())
    source: Mapped[str] = mapped_column(String(16))
    speaker_label: Mapped[str] = mapped_column(String(64))
    start_ms: Mapped[int] = mapped_column(Integer)
    end_ms: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    edited_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    provider: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class NoteItem(Base):
    __tablename__ = "note_items"
    __table_args__ = (Index(None, "meeting_id", "kind"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    meeting_id: Mapped[str] = mapped_column(_meeting_fk())
    kind: Mapped[str] = mapped_column(String(32))
    text: Mapped[str] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(String(16))
    status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    owner: Mapped[str | None] = mapped_column(String(200), nullable=True)
    due_text: Mapped[str | None] = mapped_column(String(200), nullable=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class NoteEvidence(Base):
    __tablename__ = "note_evidence"

    note_id: Mapped[int] = mapped_column(
        ForeignKey("note_items.id", ondelete="CASCADE"), primary_key=True
    )
    segment_id: Mapped[int] = mapped_column(
        ForeignKey("transcript_segments.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class MeetingSummary(Base):
    __tablename__ = "meeting_summaries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    meeting_id: Mapped[str] = mapped_column(_meeting_fk(), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    body_md: Mapped[str] = mapped_column(Text)
    structured_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ManualNotes(Base):
    """The user's own notes. Never written by AI."""

    __tablename__ = "manual_notes"

    meeting_id: Mapped[str] = mapped_column(_meeting_fk(), primary_key=True)
    body_md: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class NotesRevision(Base):
    __tablename__ = "notes_revisions"
    __table_args__ = (UniqueConstraint("meeting_id", "revision"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    meeting_id: Mapped[str] = mapped_column(_meeting_fk())
    revision: Mapped[int] = mapped_column(Integer)
    snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ChatMessage(Base):
    """A question the user asked about a meeting, or the answer to it (D20)."""

    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    meeting_id: Mapped[str] = mapped_column(_meeting_fk(), index=True)
    role: Mapped[str] = mapped_column(String(16))  # "user" | "assistant"
    text: Mapped[str] = mapped_column(Text)
    evidence_json: Mapped[list[int]] = mapped_column(JSON, default=list)  # cited segment ids
    not_in_meeting: Mapped[bool] = mapped_column(Boolean, default=False)
    partial: Mapped[bool] = mapped_column(Boolean, default=False)  # transcript was trimmed
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class FollowupDraft(Base):
    """The follow-up email drafted from a finished meeting (M15, D36). One per meeting."""

    __tablename__ = "followup_drafts"

    meeting_id: Mapped[str] = mapped_column(_meeting_fk(), primary_key=True)
    subject: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    instruction: Mapped[str | None] = mapped_column(String(300), nullable=True)
    edited: Mapped[bool] = mapped_column(Boolean, default=False)
    unknown_names_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class PrepBrief(Base):
    """A meeting's prep brief and the related meetings the user left out (M16, D40).

    The row can exist before a brief is written, to hold the exclusions.
    """

    __tablename__ = "prep_briefs"

    meeting_id: Mapped[str] = mapped_column(_meeting_fk(), primary_key=True)
    excluded_ids_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    points_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    agenda_json: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    removed: Mapped[int] = mapped_column(Integer, default=0)
    related_ids_json: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class Topic(Base):
    """A subject that comes up across meetings (M18, D44). Names are content: never logged."""

    __tablename__ = "topics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(60))
    description: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class MeetingTopic(Base):
    """A meeting tagged with a topic, by the AI or the user (M18, D44).

    ``removed`` rows remember that the user took the topic off the meeting, so
    a re-run never puts it back.
    """

    __tablename__ = "meeting_topics"

    meeting_id: Mapped[str] = mapped_column(_meeting_fk(), primary_key=True)
    topic_id: Mapped[int] = mapped_column(
        ForeignKey("topics.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    note_ids_json: Mapped[list[int]] = mapped_column(JSON, default=list)
    source: Mapped[str] = mapped_column(String(8))  # ai | user
    removed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class TopicScan(Base):
    """The last time a meeting's topics were looked for (M18, D43)."""

    __tablename__ = "topic_scans"

    meeting_id: Mapped[str] = mapped_column(_meeting_fk(), primary_key=True)
    status: Mapped[str] = mapped_column(String(8))  # done | failed
    error: Mapped[str | None] = mapped_column(String(32), nullable=True)  # a ProviderError code
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    scanned_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ChatThread(Base):
    """A conversation across meetings (M12, D23). Titles and filters only; no content."""

    __tablename__ = "chat_threads"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    filters_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ChatThreadMessage(Base):
    """A question asked across meetings, or its answer (M12).

    Citations are segment ids with no foreign key: when a meeting is deleted,
    its segments go and the citations to them are dropped when read.
    """

    __tablename__ = "chat_thread_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    thread_id: Mapped[str] = mapped_column(
        ForeignKey("chat_threads.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(16))  # "user" | "assistant"
    text: Mapped[str] = mapped_column(Text)
    evidence_json: Mapped[list[int]] = mapped_column(JSON, default=list)  # cited segment ids
    not_found: Mapped[bool] = mapped_column(Boolean, default=False)
    partial: Mapped[bool] = mapped_column(Boolean, default=False)  # more matched than was sent
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class AudioFile(Base):
    __tablename__ = "audio_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    meeting_id: Mapped[str] = mapped_column(_meeting_fk(), index=True)
    source: Mapped[str] = mapped_column(String(16))
    path: Mapped[str] = mapped_column(Text)  # relative to the data directory
    codec: Mapped[str] = mapped_column(String(16))
    bytes: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, index=True)


class Import(Base):
    """A file being imported (M24); gone once its transcript is done."""

    __tablename__ = "imports"

    meeting_id: Mapped[str] = mapped_column(_meeting_fk(), primary_key=True)
    path: Mapped[str] = mapped_column(Text)  # Stenivo's copy, relative to the data directory
    duration_ms: Mapped[int] = mapped_column(Integer)
    # Everything before this is transcribed and saved: where to continue.
    position_ms: Mapped[int] = mapped_column(Integer, default=0)
    gain: Mapped[float] = mapped_column(Float)
    silence_rms: Mapped[float] = mapped_column(Float)
    expected_speakers: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class LlmCall(Base):
    """Usage ledger for cost visibility. Never stores prompt or response content."""

    __tablename__ = "llm_calls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    meeting_id: Mapped[str | None] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), nullable=True, index=True
    )
    purpose: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(100))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value_json: Mapped[Any] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)
