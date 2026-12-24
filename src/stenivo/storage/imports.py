"""Persistence for imports (M24): Stenivo's copy of the file and how far it got."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, select, update

from stenivo.domain.enums import MeetingStatus, RecordingMode
from stenivo.storage import models as m
from stenivo.storage.db import Database


@dataclass(frozen=True)
class ImportJob:
    meeting_id: str
    path: str  # relative to the data directory
    duration_ms: int
    position_ms: int
    gain: float
    silence_rms: float
    expected_speakers: int | None


@dataclass(frozen=True)
class SavedLine:
    id: int
    start_ms: int
    end_ms: int


class ImportStore:
    def __init__(self, db: Database, data_dir: Path) -> None:
        self._db = db
        self._data_dir = data_dir.resolve()

    def file(self, relative: str) -> Path:
        return self._data_dir / relative

    async def add(self, job: ImportJob, size: int) -> None:
        """The copy is registered as this meeting's audio from the start, so
        deleting the meeting always deletes it too."""
        async with self._db.session() as session, session.begin():
            session.add(
                m.AudioFile(
                    meeting_id=job.meeting_id,
                    source="import",
                    path=job.path,
                    codec=Path(job.path).suffix.lstrip("."),
                    bytes=size,
                )
            )
            session.add(
                m.Import(
                    meeting_id=job.meeting_id,
                    path=job.path,
                    duration_ms=job.duration_ms,
                    position_ms=job.position_ms,
                    gain=job.gain,
                    silence_rms=job.silence_rms,
                    expected_speakers=job.expected_speakers,
                )
            )

    async def jobs(self) -> list[tuple[ImportJob, MeetingStatus]]:
        async with self._db.session() as session:
            rows = (
                await session.execute(
                    select(m.Import, m.Meeting.status)
                    .join(m.Meeting, m.Meeting.id == m.Import.meeting_id)
                    .order_by(m.Import.created_at)
                )
            ).all()
        return [(_job(row), MeetingStatus(status)) for row, status in rows]

    async def get(self, meeting_id: str) -> ImportJob | None:
        async with self._db.session() as session:
            row = await session.get(m.Import, meeting_id)
            return _job(row) if row is not None else None

    async def unstarted(self) -> list[str]:
        """Meetings made for a file whose import never began (or was cancelled)."""
        async with self._db.session() as session:
            return list(
                await session.scalars(
                    select(m.Meeting.id).where(
                        m.Meeting.mode == RecordingMode.IMPORTED,
                        m.Meeting.status == MeetingStatus.DRAFT,
                    )
                )
            )

    async def advance(self, meeting_id: str, position_ms: int) -> None:
        async with self._db.session() as session, session.begin():
            await session.execute(
                update(m.Import)
                .where(m.Import.meeting_id == meeting_id)
                .values(position_ms=position_ms)
            )

    async def rewind(self, job: ImportJob) -> list[SavedLine]:
        """Drop what was saved of a line that wasn't finished; return the rest in order."""
        seg = m.TranscriptSegment
        async with self._db.session() as session, session.begin():
            await session.execute(
                delete(seg).where(seg.meeting_id == job.meeting_id, seg.start_ms >= job.position_ms)
            )
            rows = await session.execute(
                select(seg.id, seg.start_ms, seg.end_ms)
                .where(seg.meeting_id == job.meeting_id)
                .order_by(seg.start_ms, seg.id)
            )
            return [SavedLine(*row) for row in rows]

    async def finish(self, job: ImportJob, *, keep_audio: bool, retention_days: int | None) -> None:
        """Forget the import; the copy goes too unless the user keeps audio (D72)."""
        async with self._db.session() as session, session.begin():
            await session.execute(delete(m.Import).where(m.Import.meeting_id == job.meeting_id))
            mine = (m.AudioFile.meeting_id == job.meeting_id, m.AudioFile.path == job.path)
            if keep_audio:
                expires = (
                    datetime.now(UTC) + timedelta(days=retention_days) if retention_days else None
                )
                await session.execute(update(m.AudioFile).where(*mine).values(expires_at=expires))
            else:
                await session.execute(delete(m.AudioFile).where(*mine))
        if not keep_audio:
            self.file(job.path).unlink(missing_ok=True)


def _job(row: m.Import) -> ImportJob:
    return ImportJob(
        meeting_id=row.meeting_id,
        path=row.path,
        duration_ms=row.duration_ms,
        position_ms=row.position_ms,
        gain=row.gain,
        silence_rms=row.silence_rms,
        expected_speakers=row.expected_speakers,
    )
