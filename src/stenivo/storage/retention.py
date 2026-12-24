"""Data retention: purge expired raw audio and, if configured, old meetings.

Runs at startup, then daily, and again soon after the retention settings
change. The *current* settings decide: shortening audio retention also
applies to audio recorded earlier. Only completed meetings are ever purged
automatically; anything recording, interrupted or needing attention is kept,
and audio of a meeting still recording or being summarised is never touched.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel
from sqlalchemy import Select, case, delete, func, literal, select

from stenivo.domain.enums import ACTIVE_STATUSES, MeetingStatus, RecordingMode
from stenivo.storage import models as m
from stenivo.storage.db import Database
from stenivo.storage.meetings import MeetingRepository
from stenivo.storage.settings_store import SettingsStore

logger = logging.getLogger(__name__)

RUN_INTERVAL = timedelta(days=1)
_BUSY = tuple(ACTIVE_STATUSES)


@dataclass(frozen=True)
class RetentionResult:
    audio_files_deleted: int = 0
    meetings_deleted: int = 0


class RetentionPreview(BaseModel):
    """What a run with these settings would delete right now."""

    audio_files: int
    meetings: int


class RetentionStatus(BaseModel):
    last_run_at: datetime | None
    audio_files_deleted: int  # by the last run
    meetings_deleted: int
    next_run_at: datetime | None


class RetentionService:
    def __init__(
        self,
        db: Database,
        data_dir: Path,
        settings: SettingsStore,
        meetings: MeetingRepository,
    ) -> None:
        self._db = db
        self._data_dir = data_dir.resolve()
        self._settings = settings
        self._meetings = meetings
        self._lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self._last_run: datetime | None = None
        self._last_result = RetentionResult()
        self._next_run: datetime | None = None

    async def run(self, now: datetime | None = None) -> RetentionResult:
        async with self._lock:
            now = now or datetime.now(UTC)
            values = (await self._settings.get()).values
            audio = 0
            if values.audio_retention_days is not None:
                audio = await self._purge_audio(now - timedelta(days=values.audio_retention_days))
            meetings = 0
            if values.meeting_retention_days is not None:
                meetings = await self._purge_meetings(
                    now - timedelta(days=values.meeting_retention_days)
                )
            result = RetentionResult(audio_files_deleted=audio, meetings_deleted=meetings)
            self._last_run, self._last_result = now, result
        if audio or meetings:
            logger.info("Retention purge", extra={"audio_files": audio, "meetings": meetings})
        return result

    async def preview(
        self,
        *,
        audio_retention_days: int | None,
        meeting_retention_days: int | None,
        now: datetime | None = None,
    ) -> RetentionPreview:
        now = now or datetime.now(UTC)
        async with self._db.session() as session:
            audio = 0
            if audio_retention_days is not None:
                cutoff = now - timedelta(days=audio_retention_days)
                audio = await session.scalar(
                    select(func.count()).select_from(self._audio_query(cutoff).subquery())
                )
            meetings = 0
            if meeting_retention_days is not None:
                cutoff = now - timedelta(days=meeting_retention_days)
                meetings = await session.scalar(
                    select(func.count()).select_from(self._meeting_query(cutoff).subquery())
                )
        return RetentionPreview(audio_files=audio or 0, meetings=meetings or 0)

    def status(self) -> RetentionStatus:
        return RetentionStatus(
            last_run_at=self._last_run,
            audio_files_deleted=self._last_result.audio_files_deleted,
            meetings_deleted=self._last_result.meetings_deleted,
            next_run_at=self._next_run,
        )

    def kick(self) -> None:
        """Run soon (the retention settings changed)."""
        self._wake.set()

    @staticmethod
    def _audio_query(cutoff: datetime) -> Select[int, str]:
        return (
            select(m.AudioFile.id, m.AudioFile.path)
            .join(m.Meeting, m.Meeting.id == m.AudioFile.meeting_id)
            .where(
                m.AudioFile.created_at < literal(cutoff, m.UTCDateTime()),
                m.Meeting.status.not_in(_BUSY),
            )
        )

    @staticmethod
    def _meeting_query(cutoff: datetime) -> Select[str]:
        # An old recording imported today is new here: count from the import (M24).
        ended = case(
            (m.Meeting.mode == RecordingMode.IMPORTED, m.Meeting.created_at),
            else_=func.coalesce(m.Meeting.ended_at, m.Meeting.created_at),
        )
        return select(m.Meeting.id).where(
            m.Meeting.status == MeetingStatus.COMPLETED,
            ended < literal(cutoff, m.UTCDateTime()),
        )

    async def _purge_audio(self, cutoff: datetime) -> int:
        async with self._db.session() as session, session.begin():
            expired = list(await session.execute(self._audio_query(cutoff)))
            if not expired:
                return 0
            await session.execute(
                delete(m.AudioFile).where(m.AudioFile.id.in_([row.id for row in expired]))
            )
        for row in expired:
            path = (self._data_dir / row.path).resolve()
            if path.is_relative_to(self._data_dir):
                path.unlink(missing_ok=True)
        return len(expired)

    async def _purge_meetings(self, cutoff: datetime) -> int:
        async with self._db.session() as session:
            ids = list(await session.scalars(self._meeting_query(cutoff)))
        for meeting_id in ids:
            await self._meetings.delete(meeting_id)
        return len(ids)

    async def run_forever(self, interval: timedelta = RUN_INTERVAL) -> None:
        """Background loop started by the app lifespan."""
        while True:
            self._wake.clear()
            try:
                await self.run()
            except Exception:
                logger.exception("Retention run failed")
            self._next_run = datetime.now(UTC) + interval
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), interval.total_seconds())
