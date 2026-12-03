"""Writing transcript segments. Reads live in storage.meetings."""

from __future__ import annotations

from sqlalchemy import update

from stenivo.storage import models as m
from stenivo.storage.db import Database

GAP_PROVIDER = "gap"
GAP_TEXT = "[Transcription unavailable for this part]"


class TranscriptRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def add_segment(
        self,
        meeting_id: str,
        *,
        source: str,
        speaker_label: str,
        start_ms: int,
        end_ms: int,
        text: str,
        provider: str,
        confidence: float | None = None,
    ) -> int:
        async with self._db.session() as session, session.begin():
            row = m.TranscriptSegment(
                meeting_id=meeting_id,
                source=source,
                speaker_label=speaker_label,
                start_ms=start_ms,
                end_ms=end_ms,
                text=text,
                provider=provider,
                confidence=confidence,
            )
            session.add(row)
            await session.flush()
            return row.id

    async def add_gap(
        self, meeting_id: str, *, source: str, speaker_label: str, start_ms: int, end_ms: int
    ) -> int:
        return await self.add_segment(
            meeting_id,
            source=source,
            speaker_label=speaker_label,
            start_ms=start_ms,
            end_ms=end_ms,
            text=GAP_TEXT,
            provider=GAP_PROVIDER,
        )

    async def mark_provider(self, meeting_id: str, *, name: str, is_local: bool) -> None:
        """Record which provider heard this meeting, and whether audio left the Mac."""
        values: dict[str, object] = {"transcription_provider": name}
        if not is_local:
            values["used_external_processing"] = True
        async with self._db.session() as session, session.begin():
            await session.execute(
                update(m.Meeting).where(m.Meeting.id == meeting_id).values(values)
            )
