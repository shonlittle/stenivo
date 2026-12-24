"""Meeting persistence: CRUD, search, manual notes, transcript reads, deletion."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Collection, Sequence
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Float, String, delete, func, literal, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from stenivo.domain.enums import (
    ACTIVE_STATUSES,
    MeetingStatus,
    MeetingType,
    NoteKind,
    RecordingMode,
    SummaryKind,
)
from stenivo.domain.meeting import (
    MeetingCounts,
    MeetingCreate,
    MeetingDetail,
    MeetingListItem,
    MeetingPage,
    MeetingQuery,
    MeetingUpdate,
    Participant,
    ParticipantEdit,
    ParticipantIn,
    SortField,
    SortOrder,
    Speaker,
    SpeakerAssignmentIn,
    SpeakerMerge,
    TranscriptPage,
    TranscriptSegmentOut,
)
from stenivo.domain.template import GENERAL_TEMPLATE, template_for_type
from stenivo.storage import models as m
from stenivo.storage.db import Database
from stenivo.storage.errors import ConflictError, InvalidReferenceError, NotFoundError
from stenivo.storage.fts import to_fts_query
from stenivo.storage.transcripts import GAP_PROVIDER

logger = logging.getLogger(__name__)

MAX_PERSON_WORDS = 6

# meeting_fts hits (title, notes, summary...) outrank transcript hits.
_SEARCH_SQL = """
SELECT meeting_id, min(rank) AS rank FROM (
    SELECT meeting_id, bm25(meeting_fts) * 2.0 AS rank
    FROM meeting_fts WHERE meeting_fts MATCH :q
    UNION ALL
    SELECT meeting_id, bm25(transcript_fts) AS rank
    FROM transcript_fts WHERE transcript_fts MATCH :q
) GROUP BY meeting_id
"""


def default_title(now: datetime) -> str:
    """e.g. "Meeting Dec 3, 2026 9:05 AM" in the machine's local time."""
    local = now.astimezone()
    hour = local.hour % 12 or 12
    return f"Meeting {local:%b} {local.day}, {local.year} {hour}:{local:%M %p}"


class MeetingRepository:
    def __init__(self, db: Database, data_dir: Path) -> None:
        self._db = db
        self._data_dir = data_dir.resolve()

    # ---------------------------------------------------------------- create

    async def create(
        self, data: MeetingCreate, *, default_template_id: str, imported: bool = False
    ) -> MeetingDetail:
        now = datetime.now(UTC)
        async with self._db.session() as session, session.begin():
            if data.template_id is not None:
                await self._require_template(session, data.template_id)
                template_id = data.template_id
            else:
                template_id = await _type_template(
                    session, MeetingType(data.meeting_type), default_template_id
                )
            meeting = m.Meeting(
                id=str(uuid.uuid4()),
                title=data.title or default_title(now),
                meeting_type=data.meeting_type,
                mode=RecordingMode.IMPORTED if imported else data.mode,
                status=MeetingStatus.DRAFT,
                template_id=template_id,
                language=data.language,
                created_at=now,
                updated_at=now,
                participants=_participants(data.participants),
                manual_notes=m.ManualNotes(body_md="", updated_at=now),
            )
            if data.event is not None:
                meeting.calendar_event_id = data.event.event_id
                meeting.scheduled_start = data.event.start.astimezone(UTC)
                meeting.scheduled_end = data.event.end.astimezone(UTC)
                meeting.join_url = data.event.join_url
            session.add(meeting)
            await session.flush()
            await _reindex(session, meeting)
            detail = await _detail(session, meeting)
        logger.info("Meeting created", extra={"meeting_id": detail.id})
        return detail

    # ------------------------------------------------------------------ read

    async def get(self, meeting_id: str) -> MeetingDetail:
        async with self._db.session() as session:
            return await _detail(session, await _load(session, meeting_id))

    async def for_events(self, event_ids: Sequence[str]) -> dict[str, tuple[str, MeetingStatus]]:
        """The meeting each calendar event occurrence belongs to (M20).

        A recorded meeting (any status but draft) wins over drafts, since the
        event then needs no reminder; otherwise the newest draft is offered.
        """
        if not event_ids:
            return {}
        async with self._db.session() as session:
            rows = (
                await session.execute(
                    select(m.Meeting.calendar_event_id, m.Meeting.id, m.Meeting.status)
                    .where(m.Meeting.calendar_event_id.in_(list(event_ids)))
                    .order_by(m.Meeting.created_at)
                )
            ).all()
        found: dict[str, tuple[str, MeetingStatus]] = {}
        for event_id, meeting_id, status in rows:
            if event_id is None:
                continue
            current = found.get(event_id)
            if current is not None and current[1] != MeetingStatus.DRAFT:
                continue
            found[event_id] = (meeting_id, MeetingStatus(status))
        return found

    async def list(
        self,
        query: MeetingQuery,
        *,
        statuses: Collection[MeetingStatus] | None = None,
        person: str | None = None,
    ) -> MeetingPage:
        """``statuses`` and ``person`` are for the MCP server (M21): only these
        statuses, and a participant whose name or email holds every word."""
        stmt: Select[m.Meeting] = select(m.Meeting)
        if statuses is not None:
            stmt = stmt.where(m.Meeting.status.in_([s.value for s in statuses]))
        for word in (person or "").split()[:MAX_PERSON_WORDS]:
            like = f"%{_escape_like(word.lower())}%"
            stmt = stmt.where(
                select(m.Participant.id)
                .where(
                    m.Participant.meeting_id == m.Meeting.id,
                    or_(
                        func.lower(m.Participant.display_name).like(like, escape="\\"),
                        func.lower(func.coalesce(m.Participant.email, "")).like(like, escape="\\"),
                    ),
                )
                .exists()
            )
        meeting_date = func.coalesce(m.Meeting.started_at, m.Meeting.created_at)

        fts = to_fts_query(query.q)
        hits = None
        if query.q and fts is None:
            # Only punctuation was typed: nothing can match.
            return MeetingPage(items=[], total=0, limit=query.limit, offset=query.offset)
        if fts is not None:
            hits = (
                text(_SEARCH_SQL)
                .bindparams(q=fts)
                .columns(meeting_id=String, rank=Float)
                .subquery("hits")
            )
            stmt = stmt.join(hits, hits.c.meeting_id == m.Meeting.id)

        if query.meeting_type is not None:
            stmt = stmt.where(m.Meeting.meeting_type == query.meeting_type)
        if query.status is not None:
            stmt = stmt.where(m.Meeting.status == query.status)
        if query.date_from is not None:
            stmt = stmt.where(meeting_date >= literal(query.date_from, m.UTCDateTime()))
        if query.date_to is not None:
            stmt = stmt.where(meeting_date <= literal(query.date_to, m.UTCDateTime()))
        if query.topic_id is not None:
            stmt = stmt.where(
                select(m.MeetingTopic.meeting_id)
                .where(
                    m.MeetingTopic.meeting_id == m.Meeting.id,
                    m.MeetingTopic.topic_id == query.topic_id,
                    m.MeetingTopic.removed.is_(False),
                )
                .exists()
            )

        sort = query.sort or (SortField.RELEVANCE if hits is not None else SortField.CREATED_AT)
        if sort is SortField.RELEVANCE and hits is not None:
            order_by = [hits.c.rank.asc(), m.Meeting.created_at.desc()]
        else:
            column = {
                SortField.RELEVANCE: m.Meeting.created_at,
                SortField.CREATED_AT: m.Meeting.created_at,
                SortField.STARTED_AT: meeting_date,
                SortField.TITLE: func.lower(m.Meeting.title),
                SortField.DURATION: m.Meeting.duration_ms,
            }[sort]
            primary = column.asc() if query.order is SortOrder.ASC else column.desc()
            order_by = [primary, m.Meeting.id.asc()]

        async with self._db.session() as session:
            total = await session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
            rows = await session.scalars(
                stmt.order_by(*order_by).limit(query.limit).offset(query.offset)
            )
            items = [_list_item(meeting) for meeting in rows]
        return MeetingPage(items=items, total=total, limit=query.limit, offset=query.offset)

    async def transcript(self, meeting_id: str, *, after_id: int, limit: int) -> TranscriptPage:
        async with self._db.session() as session:
            await _load(session, meeting_id)
            rows = list(
                await session.scalars(
                    select(m.TranscriptSegment)
                    .where(
                        m.TranscriptSegment.meeting_id == meeting_id,
                        m.TranscriptSegment.id > after_id,
                    )
                    .order_by(m.TranscriptSegment.id)
                    .limit(limit + 1)
                )
            )
            names = await _speaker_names(session, meeting_id)
        more = len(rows) > limit
        rows = rows[:limit]
        return TranscriptPage(
            items=[
                TranscriptSegmentOut(
                    id=r.id,
                    source=r.source,
                    speaker_label=r.speaker_label,
                    start_ms=r.start_ms,
                    end_ms=r.end_ms,
                    text=r.edited_text if r.edited_text is not None else r.text,
                    edited=r.edited_text is not None,
                    speaker_name=names.get((r.source, r.speaker_label)),
                )
                for r in rows
            ],
            next_after_id=rows[-1].id if more and rows else None,
        )

    # ---------------------------------------------------------------- update

    async def update(
        self, meeting_id: str, patch: MeetingUpdate, *, default_template_id: str = "general"
    ) -> MeetingDetail:
        async with self._db.session() as session, session.begin():
            meeting = await _load(session, meeting_id)
            changes = patch.model_dump(exclude_unset=True)
            not_started = (
                meeting.status == MeetingStatus.DRAFT and meeting.template_snapshot_json is None
            )
            if changes.get("mode") not in (None, meeting.mode) and (
                meeting.status != MeetingStatus.DRAFT
            ):
                raise ConflictError("Recording mode can only change before recording starts")
            if changes.get("template_id") not in (None, meeting.template_id):
                if not not_started:
                    raise ConflictError("The template can only change before recording starts")
                await self._require_template(session, changes["template_id"])
            elif (
                not_started
                and changes.get("template_id") is None
                and changes.get("meeting_type") not in (None, meeting.meeting_type)
            ):
                # D27: a new type brings its template, until recording starts.
                changes["template_id"] = await _type_template(
                    session, MeetingType(changes["meeting_type"]), default_template_id
                )
            for field in ("title", "meeting_type", "mode", "template_id"):
                if changes.get(field) is not None:
                    setattr(meeting, field, changes[field])
            if patch.participants is not None:
                _edit_participants(meeting, patch.participants)
            meeting.updated_at = datetime.now(UTC)
            await session.flush()
            await _reindex(session, meeting)
            return await _detail(session, meeting)

    async def set_manual_notes(self, meeting_id: str, body_md: str) -> datetime:
        now = datetime.now(UTC)
        async with self._db.session() as session, session.begin():
            meeting = await _load(session, meeting_id)
            if meeting.manual_notes is None:
                meeting.manual_notes = m.ManualNotes(body_md=body_md, updated_at=now)
            else:
                meeting.manual_notes.body_md = body_md
                meeting.manual_notes.updated_at = now
            await session.flush()
            await _reindex(session, meeting)
        return now

    # -------------------------------------------------------------- speakers

    async def speakers(self, meeting_id: str) -> list[Speaker]:
        """Speaker labels heard in the transcript, with the user's matches."""
        async with self._db.session() as session:
            await _load(session, meeting_id)
            heard = (
                await session.execute(
                    select(
                        m.TranscriptSegment.source,
                        m.TranscriptSegment.speaker_label,
                        func.count(),
                    )
                    .where(
                        m.TranscriptSegment.meeting_id == meeting_id,
                        m.TranscriptSegment.provider != GAP_PROVIDER,
                    )
                    .group_by(m.TranscriptSegment.source, m.TranscriptSegment.speaker_label)
                    # In order of first appearance: "Speaker 10" after "Speaker 2".
                    .order_by(m.TranscriptSegment.source, func.min(m.TranscriptSegment.start_ms))
                )
            ).all()
            assigned = {
                (a.source, a.speaker_label): a.participant_id
                for a in await session.scalars(
                    select(m.SpeakerAssignment).where(m.SpeakerAssignment.meeting_id == meeting_id)
                )
            }
        return [
            Speaker(
                source=source,
                speaker_label=label,
                segments=count,
                participant_id=assigned.get((source, label)),
            )
            for source, label, count in heard
        ]

    async def set_speakers(
        self, meeting_id: str, assignments: Sequence[SpeakerAssignmentIn]
    ) -> list[Speaker]:
        """Match speaker labels to this meeting's participants (null clears a match)."""
        async with self._db.session() as session, session.begin():
            meeting = await _load(session, meeting_id)
            own = {p.id for p in meeting.participants}
            for a in assignments:
                if a.participant_id is not None and a.participant_id not in own:
                    raise InvalidReferenceError(
                        f"Participant {a.participant_id} is not in this meeting"
                    )
                await session.execute(
                    delete(m.SpeakerAssignment).where(
                        m.SpeakerAssignment.meeting_id == meeting_id,
                        m.SpeakerAssignment.source == a.source,
                        m.SpeakerAssignment.speaker_label == a.speaker_label,
                    )
                )
                if a.participant_id is not None:
                    session.add(
                        m.SpeakerAssignment(
                            meeting_id=meeting_id,
                            source=a.source,
                            speaker_label=a.speaker_label,
                            participant_id=a.participant_id,
                        )
                    )
            meeting.updated_at = datetime.now(UTC)
        logger.info(
            "Speakers matched", extra={"meeting_id": meeting_id, "changes": len(assignments)}
        )
        return await self.speakers(meeting_id)

    async def merge_speakers(self, meeting_id: str, merge: SpeakerMerge) -> list[Speaker]:
        """Relabel one speaker's lines as another's (voice separation got it wrong).

        The merged label's participant match carries over if the kept label has none.
        """
        if merge.from_label == merge.into_label:
            raise InvalidReferenceError("Choose two different speakers to merge.")
        async with self._db.session() as session, session.begin():
            meeting = await _load(session, meeting_id)
            if meeting.status in ACTIVE_STATUSES:
                raise ConflictError(
                    "Merge speakers once the meeting has stopped and been summarised."
                )
            segments = m.TranscriptSegment
            moved = await session.execute(
                update(segments)
                .where(
                    segments.meeting_id == meeting_id,
                    segments.source == merge.source,
                    segments.speaker_label == merge.from_label,
                )
                .values(speaker_label=merge.into_label)
            )
            if not moved.rowcount:  # pyright: ignore
                raise InvalidReferenceError(f"No lines are labelled {merge.from_label}.")
            assignments = {
                a.speaker_label: a
                for a in await session.scalars(
                    select(m.SpeakerAssignment).where(
                        m.SpeakerAssignment.meeting_id == meeting_id,
                        m.SpeakerAssignment.source == merge.source,
                        m.SpeakerAssignment.speaker_label.in_([merge.from_label, merge.into_label]),
                    )
                )
            }
            old = assignments.get(merge.from_label)
            if old is not None:
                participant_id = old.participant_id
                await session.delete(old)
                await session.flush()
                if merge.into_label not in assignments:
                    session.add(
                        m.SpeakerAssignment(
                            meeting_id=meeting_id,
                            source=merge.source,
                            speaker_label=merge.into_label,
                            participant_id=participant_id,
                        )
                    )
            meeting.updated_at = datetime.now(UTC)
        logger.info("Speakers merged", extra={"meeting_id": meeting_id})
        return await self.speakers(meeting_id)

    # ---------------------------------------------------------------- delete

    async def delete(self, meeting_id: str) -> None:
        """Delete a meeting and everything derived from it, including audio files."""
        async with self._db.session() as session, session.begin():
            meeting = await _load(session, meeting_id)
            if meeting.status in (MeetingStatus.RECORDING, MeetingStatus.PAUSED):
                raise ConflictError("Stop recording before deleting this meeting.")
            if meeting.status == MeetingStatus.IMPORTING:
                raise ConflictError("This recording is still being imported. Cancel it instead.")
            if meeting.status == MeetingStatus.FINALIZING:
                raise ConflictError(
                    "The summary is still being written. Delete the meeting once it is done."
                )
            audio_paths = list(
                await session.scalars(
                    select(m.AudioFile.path).where(m.AudioFile.meeting_id == meeting_id)
                )
            )
            await session.execute(
                text("DELETE FROM meeting_fts WHERE meeting_id = :id").bindparams(id=meeting_id)
            )
            await session.execute(delete(m.Meeting).where(m.Meeting.id == meeting_id))
        self._unlink(audio_paths)
        logger.info("Meeting deleted", extra={"meeting_id": meeting_id})

    def _unlink(self, relative_paths: Sequence[str]) -> None:
        for relative in relative_paths:
            path = (self._data_dir / relative).resolve()
            if not path.is_relative_to(self._data_dir):
                logger.warning("Refusing to delete audio outside the data directory")
                continue
            path.unlink(missing_ok=True)

    # --------------------------------------------------------------- helpers

    @staticmethod
    async def _require_template(session: AsyncSession, template_id: str) -> None:
        if await session.get(m.Template, template_id) is None:
            raise InvalidReferenceError(f"Unknown template: {template_id}")


def _participants(items: Sequence[ParticipantIn]) -> list[m.Participant]:
    return [
        m.Participant(position=i, display_name=p.display_name, email=p.email, role=p.role)
        for i, p in enumerate(items)
    ]


def _edit_participants(meeting: m.Meeting, edits: Sequence[ParticipantEdit]) -> None:
    """Apply the edited list in place: kept ids stay (with their speaker links)."""
    existing = {p.id: p for p in meeting.participants}
    unknown = sorted(e.id for e in edits if e.id is not None and e.id not in existing)
    if unknown:
        raise InvalidReferenceError(f"Unknown participant: {unknown[0]}")
    kept: list[m.Participant] = []
    seen: set[int] = set()
    for position, edit in enumerate(edits):
        if edit.id is not None and edit.id not in seen:
            seen.add(edit.id)
            row = existing[edit.id]
            row.display_name, row.email, row.role = edit.display_name, edit.email, edit.role
            row.position = position
        else:
            row = m.Participant(
                position=position, display_name=edit.display_name, email=edit.email, role=edit.role
            )
        kept.append(row)
    meeting.participants[:] = kept  # delete-orphan removes the rest; links go null


async def _speaker_names(session: AsyncSession, meeting_id: str) -> dict[tuple[str, str], str]:
    rows = await session.execute(
        select(
            m.SpeakerAssignment.source,
            m.SpeakerAssignment.speaker_label,
            m.Participant.display_name,
        )
        .join(m.Participant, m.Participant.id == m.SpeakerAssignment.participant_id)
        .where(m.SpeakerAssignment.meeting_id == meeting_id)
    )
    return {(source, label): name for source, label, name in rows}


async def _load(session: AsyncSession, meeting_id: str) -> m.Meeting:
    meeting = await session.get(m.Meeting, meeting_id)
    if meeting is None:
        raise NotFoundError("This meeting no longer exists. It may have been deleted.")
    return meeting


def _escape_like(word: str) -> str:
    return word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _list_item(meeting: m.Meeting) -> MeetingListItem:
    return MeetingListItem.model_validate(
        {
            **_common(meeting),
            "participants": [p.display_name for p in meeting.participants],
        }
    )


def _common(meeting: m.Meeting) -> dict[str, object]:
    return {
        "id": meeting.id,
        "title": meeting.title,
        "meeting_type": meeting.meeting_type,
        "mode": meeting.mode,
        "status": meeting.status,
        "created_at": meeting.created_at,
        "started_at": meeting.started_at,
        "ended_at": meeting.ended_at,
        "duration_ms": meeting.duration_ms,
        "summary_preview": meeting.summary_preview,
    }


async def _detail(session: AsyncSession, meeting: m.Meeting) -> MeetingDetail:
    segments = await session.scalar(
        select(func.count()).where(m.TranscriptSegment.meeting_id == meeting.id)
    )
    notes = (
        await session.execute(
            select(m.NoteItem.kind, func.count())
            .where(m.NoteItem.meeting_id == meeting.id, m.NoteItem.deleted.is_(False))
            .group_by(m.NoteItem.kind)
        )
    ).all()
    by_kind = {kind: count for kind, count in notes}
    return MeetingDetail.model_validate(
        {
            **_common(meeting),
            "template_id": meeting.template_id,
            "template_name": await _template_name(session, meeting),
            "template_locked": meeting.template_snapshot_json is not None,
            "language": meeting.language,
            "updated_at": meeting.updated_at,
            "participants": [Participant.model_validate(p) for p in meeting.participants],
            "manual_notes": meeting.manual_notes.body_md if meeting.manual_notes else "",
            "transcription_provider": meeting.transcription_provider,
            "llm_provider": meeting.llm_provider,
            "used_external_processing": meeting.used_external_processing,
            "stop_reason": meeting.stop_reason,
            "last_speech_at": meeting.last_speech_at,
            "calendar_event_id": meeting.calendar_event_id,
            "scheduled_start": meeting.scheduled_start,
            "scheduled_end": meeting.scheduled_end,
            "join_url": meeting.join_url,
            "counts": MeetingCounts(
                transcript_segments=segments or 0,
                notes=sum(by_kind.values()),
                action_items=by_kind.get(NoteKind.ACTION_ITEM, 0),
            ),
        }
    )


async def _type_template(
    session: AsyncSession, meeting_type: MeetingType, default_template_id: str
) -> str:
    """The template for a type; a default that was deleted falls back to General."""
    template_id = template_for_type(meeting_type, default_template_id)
    if await session.get(m.Template, template_id) is None:
        return GENERAL_TEMPLATE.id
    return template_id


async def _template_name(session: AsyncSession, meeting: m.Meeting) -> str:
    if meeting.template_snapshot_json is not None:
        return str(meeting.template_snapshot_json.get("name", GENERAL_TEMPLATE.name))
    if meeting.template_id is not None:
        row = await session.get(m.Template, meeting.template_id)
        if row is not None:
            return row.name
    return GENERAL_TEMPLATE.name


async def _reindex(session: AsyncSession, meeting: m.Meeting) -> None:
    """Rebuild the meeting's row in meeting_fts from its current data."""
    notes = await session.scalars(
        select(m.NoteItem.text).where(
            m.NoteItem.meeting_id == meeting.id, m.NoteItem.deleted.is_(False)
        )
    )
    final_summary = await session.scalar(
        select(m.MeetingSummary.body_md)
        .where(
            m.MeetingSummary.meeting_id == meeting.id,
            m.MeetingSummary.kind == SummaryKind.FINAL,
        )
        .order_by(m.MeetingSummary.id.desc())
        .limit(1)
    )
    await session.execute(
        text("DELETE FROM meeting_fts WHERE meeting_id = :id").bindparams(id=meeting.id)
    )
    await session.execute(
        text(
            "INSERT INTO meeting_fts(meeting_id, title, participants, summary, notes, manual_notes)"
            " VALUES (:id, :title, :participants, :summary, :notes, :manual)"
        ).bindparams(
            id=meeting.id,
            title=meeting.title,
            participants=" ".join(
                " ".join(filter(None, (p.display_name, p.email, p.role)))
                for p in meeting.participants
            ),
            summary=final_summary or meeting.summary_preview or "",
            notes="\n".join(notes),
            manual=meeting.manual_notes.body_md if meeting.manual_notes else "",
        )
    )


async def reindex_meeting(db: Database, meeting_id: str) -> None:
    """Public hook for engines that change notes or summaries (M5/M6)."""
    async with db.session() as session, session.begin():
        await _reindex(session, await _load(session, meeting_id))
