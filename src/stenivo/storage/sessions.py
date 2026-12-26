"""Persistence for recording sessions: guarded status changes, spans, durations.

Status changes are compare-and-set: a transition only applies if the meeting
is still in the expected status, so two requests can't both start a meeting.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from stenivo.audio.recorder import RecordedFile
from stenivo.domain.enums import MeetingStatus, RecordingMode
from stenivo.domain.session import Action, next_status
from stenivo.storage import models as m
from stenivo.storage.db import Database
from stenivo.storage.errors import ConflictError, NotFoundError
from stenivo.storage.templates import TemplateRepository

logger = logging.getLogger(__name__)

LIVE_STATUSES = (MeetingStatus.RECORDING, MeetingStatus.PAUSED, MeetingStatus.FINALIZING)


class SessionStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def status(self, meeting_id: str) -> tuple[MeetingStatus, str, int]:
        """(status, mode, duration_ms)."""
        async with self._db.session() as session:
            row = (
                await session.execute(
                    select(m.Meeting.status, m.Meeting.mode, m.Meeting.duration_ms).where(
                        m.Meeting.id == meeting_id
                    )
                )
            ).first()
        if row is None:
            raise NotFoundError("This meeting no longer exists. It may have been deleted.")
        return MeetingStatus(row[0]), row[1], row[2]

    async def participant_names(self, meeting_id: str) -> list[str]:
        async with self._db.session() as session:
            names = await session.scalars(
                select(m.Participant.display_name)
                .where(m.Participant.meeting_id == meeting_id)
                .order_by(m.Participant.position, m.Participant.id)
            )
            return list(names)

    async def transition(self, meeting_id: str, action: Action, **fields: object) -> MeetingStatus:
        """Apply ``action`` if allowed from the current status; returns the new status."""
        current, _, _ = await self.status(meeting_id)
        new = next_status(current, action)
        now = datetime.now(UTC)
        values: dict[str, object] = {"status": new, "updated_at": now, **fields}
        async with self._db.session() as session, session.begin():
            result = await session.execute(
                update(m.Meeting)
                .where(m.Meeting.id == meeting_id, m.Meeting.status == current)
                .values(values)
                .execution_options(synchronize_session=False)
            )
            rowcount: int = result.rowcount  # pyright: ignore
            if rowcount != 1:
                raise ConflictError("The meeting changed state; try again")
        logger.info(
            "Meeting status",
            extra={"meeting_id": meeting_id, "from": current.value, "to": new.value},
        )
        return new

    async def complete(self, meeting_id: str) -> None:
        """``ended_at`` is now, or for an imported recording when that one ended (M24)."""
        async with self._db.session() as session:
            meeting = await session.get(m.Meeting, meeting_id)
        ended = datetime.now(UTC)
        if meeting is not None and meeting.mode == RecordingMode.IMPORTED and meeting.started_at:
            ended = meeting.started_at + timedelta(milliseconds=meeting.duration_ms)
        await self.transition(meeting_id, "complete", ended_at=ended)

    async def mark_started(self, meeting_id: str, at: datetime) -> None:
        async with self._db.session() as session, session.begin():
            await session.execute(
                update(m.Meeting)
                .where(m.Meeting.id == meeting_id, m.Meeting.started_at.is_(None))
                .values(started_at=at)
            )
        # D28: the notes use a frozen copy of the template from the first recording on.
        await TemplateRepository(self._db).take_snapshot(meeting_id)

    async def open_span(self, meeting_id: str, at: datetime) -> int:
        async with self._db.session() as session, session.begin():
            span = m.RecordingSpan(meeting_id=meeting_id, started_at=at)
            session.add(span)
            await session.flush()
            return span.id

    async def close_span(self, span_id: int, at: datetime, paused_ms: int) -> None:
        async with self._db.session() as session, session.begin():
            await session.execute(
                update(m.RecordingSpan)
                .where(m.RecordingSpan.id == span_id)
                .values(ended_at=at, paused_ms=paused_ms)
            )

    async def save_duration(self, meeting_id: str, duration_ms: int) -> None:
        async with self._db.session() as session, session.begin():
            await session.execute(
                update(m.Meeting)
                .where(m.Meeting.id == meeting_id)
                .values(duration_ms=duration_ms, updated_at=datetime.now(UTC))
            )

    async def add_audio_files(
        self, meeting_id: str, files: Iterable[RecordedFile], retention_days: int | None
    ) -> None:
        expires = datetime.now(UTC) + timedelta(days=retention_days) if retention_days else None
        async with self._db.session() as session, session.begin():
            for f in files:
                session.add(
                    m.AudioFile(
                        meeting_id=meeting_id,
                        source=f.source.value,
                        path=f.relative_path,
                        codec="flac",
                        bytes=f.bytes,
                        expires_at=expires,
                    )
                )

    async def recover_interrupted(self) -> list[str]:
        """At startup: meetings left live by a crash become ``interrupted``."""
        now = datetime.now(UTC)
        async with self._db.session() as session, session.begin():
            ids = list(
                await session.scalars(
                    select(m.Meeting.id).where(m.Meeting.status.in_(LIVE_STATUSES))
                )
            )
            if not ids:
                return []
            await session.execute(
                update(m.Meeting)
                .where(m.Meeting.id.in_(ids))
                .values(status=MeetingStatus.INTERRUPTED, updated_at=now)
            )
            await session.execute(
                update(m.RecordingSpan)
                .where(m.RecordingSpan.meeting_id.in_(ids), m.RecordingSpan.ended_at.is_(None))
                .values(ended_at=now)
            )
        logger.warning("Recovered interrupted meetings", extra={"count": len(ids)})
        return ids

    async def revert_start(self, meeting_id: str, previous: MeetingStatus) -> None:
        """Undo a ``start`` whose devices failed to open."""
        values: dict[str, object] = {"status": previous, "updated_at": datetime.now(UTC)}
        if previous == MeetingStatus.DRAFT:
            values["template_snapshot_json"] = None  # never recorded: template stays editable
        async with self._db.session() as session, session.begin():
            await session.execute(
                update(m.Meeting)
                .where(m.Meeting.id == meeting_id, m.Meeting.status == MeetingStatus.RECORDING)
                .values(values)
            )

    async def mark_interrupted(self, meeting_id: str) -> None:
        async with self._db.session() as session, session.begin():
            await session.execute(
                update(m.Meeting)
                .where(m.Meeting.id == meeting_id, m.Meeting.status.in_(LIVE_STATUSES))
                .values(status=MeetingStatus.INTERRUPTED, updated_at=datetime.now(UTC))
            )
