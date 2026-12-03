"""Data retention: purge expired raw audio and, if configured, old meetings.

Runs at startup and then daily. Only completed meetings are ever purged
automatically; anything recording, interrupted or needing attention is kept.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, func, literal, select

from stenivo.domain.enums import MeetingStatus
from stenivo.storage import models as m
from stenivo.storage.db import Database
from stenivo.storage.meetings import MeetingRepository
from stenivo.storage.settings_store import SettingsStore

logger = logging.getLogger(__name__)

RUN_INTERVAL = timedelta(days=1)


@dataclass(frozen=True)
class RetentionResult:
    audio_files_deleted: int = 0
    meetings_deleted: int = 0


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

    async def run(self, now: datetime | None = None) -> RetentionResult:
        now = now or datetime.now(UTC)
        values = (await self._settings.get()).values
        audio = await self._purge_audio(now)
        meetings = 0
        if values.meeting_retention_days is not None:
            meetings = await self._purge_meetings(
                now - timedelta(days=values.meeting_retention_days)
            )
        result = RetentionResult(audio_files_deleted=audio, meetings_deleted=meetings)
        if audio or meetings:
            logger.info(
                "Retention purge",
                extra={"audio_files": audio, "meetings": meetings},
            )
        return result

    async def _purge_audio(self, now: datetime) -> int:
        async with self._db.session() as session, session.begin():
            expired = list(
                await session.execute(
                    select(m.AudioFile.id, m.AudioFile.path).where(
                        m.AudioFile.expires_at.is_not(None),
                        m.AudioFile.expires_at <= now,
                    )
                )
            )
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
        ended = func.coalesce(m.Meeting.ended_at, m.Meeting.created_at)
        async with self._db.session() as session:
            ids = list(
                await session.scalars(
                    select(m.Meeting.id).where(
                        m.Meeting.status == MeetingStatus.COMPLETED,
                        ended < literal(cutoff, m.UTCDateTime()),
                    )
                )
            )
        for meeting_id in ids:
            await self._meetings.delete(meeting_id)
        return len(ids)

    async def run_forever(self) -> None:
        """Background loop started by the app lifespan."""
        while True:
            try:
                await self.run()
            except Exception:
                logger.exception("Retention run failed")
            await asyncio.sleep(RUN_INTERVAL.total_seconds())
