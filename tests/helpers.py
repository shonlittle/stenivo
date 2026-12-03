"""Builders for rows that later milestones write (segments, notes, audio...)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import update

from stenivo.domain.enums import MeetingStatus, NoteKind, NoteOrigin, SummaryKind
from stenivo.storage import models as m
from stenivo.storage.db import Database


async def add_segments(db: Database, meeting_id: str, *texts: str) -> list[int]:
    ids: list[int] = []
    async with db.session() as session, session.begin():
        for i, text in enumerate(texts):
            row = m.TranscriptSegment(
                meeting_id=meeting_id,
                source="system",
                speaker_label="Others",
                start_ms=i * 1000,
                end_ms=i * 1000 + 900,
                text=text,
                provider="fake",
            )
            session.add(row)
            await session.flush()
            ids.append(row.id)
    return ids


async def set_status(
    db: Database, meeting_id: str, status: MeetingStatus, **fields: object
) -> None:
    async with db.session() as session, session.begin():
        await session.execute(
            update(m.Meeting).where(m.Meeting.id == meeting_id).values(status=status, **fields)
        )


async def add_everything(db: Database, data_dir: Path, meeting_id: str) -> Path:
    """One row in every child table, plus an audio file on disk. Returns the file."""
    [segment_id] = await add_segments(db, meeting_id, "we will ship on friday")
    audio = data_dir / "audio" / f"{meeting_id}-mic.flac"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"fLaC")
    now = datetime.now(UTC)
    async with db.session() as session, session.begin():
        note = m.NoteItem(
            meeting_id=meeting_id,
            kind=NoteKind.DECISION,
            text="Ship on Friday",
            origin=NoteOrigin.AI,
        )
        session.add(note)
        await session.flush()
        session.add_all(
            [
                m.NoteEvidence(note_id=note.id, segment_id=segment_id),
                m.RecordingSpan(meeting_id=meeting_id, started_at=now),
                m.SpeakerAssignment(meeting_id=meeting_id, source="system", speaker_label="A"),
                m.MeetingSummary(meeting_id=meeting_id, kind=SummaryKind.FINAL, body_md="x"),
                m.NotesRevision(meeting_id=meeting_id, revision=1, snapshot_json={}),
                m.AudioFile(
                    meeting_id=meeting_id,
                    source="mic",
                    path=str(audio.relative_to(data_dir)),
                    codec="flac",
                ),
                m.LlmCall(meeting_id=meeting_id, purpose="notes", model="m", status="ok"),
            ]
        )
    return audio
