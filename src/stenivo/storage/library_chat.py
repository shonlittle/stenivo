"""Conversations across meetings (M12, D22 to D24): threads and the search behind them.

``ThreadRepository`` keeps threads and their messages; content is never
logged. A citation is a segment id with no foreign key, so when a meeting is
deleted its citations disappear the next time the thread is read and the
answer is marked ``sources_deleted``.

``LibrarySearch`` runs the full-text queries over finished meetings (live
meetings are left out). Search text has already been made safe by
``storage.fts``; nothing here passes user text to MATCH directly.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import Float, Integer, Select, String, delete, func, literal, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from stenivo.domain.chat import ChatRole
from stenivo.domain.enums import ACTIVE_STATUSES, MeetingType
from stenivo.domain.library_chat import (
    DEFAULT_THREAD_TITLE,
    LibraryCitation,
    LibraryMessageView,
    LibrarySource,
    ThreadCreate,
    ThreadFilters,
    ThreadPatch,
    ThreadSummary,
)
from stenivo.notes.validate import SegmentRef
from stenivo.storage import models as m
from stenivo.storage.db import Database
from stenivo.storage.errors import NotFoundError
from stenivo.storage.transcripts import GAP_PROVIDER

#: Shown for a thread until its first question names it.
THREAD_TITLE_CHARS = 60


@dataclass(frozen=True)
class NewLibraryAnswer:
    text: str
    evidence: Sequence[int]
    not_found: bool
    partial: bool
    model: str


class ThreadRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def list(self) -> list[ThreadSummary]:
        """Most recently used first."""
        async with self._db.session() as session:
            rows = await session.scalars(
                select(m.ChatThread).order_by(m.ChatThread.updated_at.desc(), m.ChatThread.id)
            )
            return [_summary(row) for row in rows]

    async def create(self, data: ThreadCreate) -> ThreadSummary:
        now = datetime.now(UTC)
        async with self._db.session() as session, session.begin():
            row = m.ChatThread(
                id=str(uuid.uuid4()),
                title=data.title or DEFAULT_THREAD_TITLE,
                filters_json=data.filters.model_dump(mode="json"),
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            await session.flush()
            return _summary(row)

    async def get(self, thread_id: str) -> ThreadSummary:
        async with self._db.session() as session:
            return _summary(await _load(session, thread_id))

    async def patch(self, thread_id: str, data: ThreadPatch) -> ThreadSummary:
        async with self._db.session() as session, session.begin():
            row = await _load(session, thread_id)
            if data.title is not None:
                row.title = data.title
            if data.filters is not None:
                row.filters_json = data.filters.model_dump(mode="json")
            row.updated_at = datetime.now(UTC)
            await session.flush()
            return _summary(row)

    async def delete(self, thread_id: str) -> None:
        async with self._db.session() as session, session.begin():
            await _load(session, thread_id)
            await session.execute(delete(m.ChatThread).where(m.ChatThread.id == thread_id))

    async def messages(
        self, thread_id: str, *, limit: int | None = None
    ) -> list[LibraryMessageView]:
        """Oldest first; with ``limit``, only the most recent ``limit`` messages."""
        async with self._db.session() as session:
            query = (
                select(m.ChatThreadMessage)
                .where(m.ChatThreadMessage.thread_id == thread_id)
                .order_by(m.ChatThreadMessage.id.desc())
            )
            if limit is not None:
                query = query.limit(limit)
            rows = list(await session.scalars(query))
            rows.reverse()
            return await _views(session, rows)

    async def add_exchange(
        self, thread_id: str, question: str, answer: NewLibraryAnswer
    ) -> list[LibraryMessageView]:
        """Save a question and its answer together; the first question names the thread."""
        now = datetime.now(UTC)
        async with self._db.session() as session, session.begin():
            thread = await _load(session, thread_id)
            if thread.title == DEFAULT_THREAD_TITLE:
                thread.title = _title_from(question)
            thread.updated_at = now
            asked = m.ChatThreadMessage(thread_id=thread_id, role="user", text=question)
            answered = m.ChatThreadMessage(
                thread_id=thread_id,
                role="assistant",
                text=answer.text,
                evidence_json=list(answer.evidence),
                not_found=answer.not_found,
                partial=answer.partial,
                model=answer.model,
            )
            session.add_all([asked, answered])
            await session.flush()
            return await _views(session, [asked, answered])


# ----------------------------------------------------------------- search


@dataclass(frozen=True)
class SearchScope:
    """Finished meetings in a UTC window, optionally of one type."""

    start: datetime | None = None  # inclusive
    end: datetime | None = None  # exclusive
    meeting_type: MeetingType | None = None


@dataclass(frozen=True)
class SegmentHit:
    meeting_id: str
    segment_id: int
    score: float  # higher is better


@dataclass(frozen=True)
class MeetingHit:
    meeting_id: str
    score: float  # higher is better


@dataclass(frozen=True)
class MeetingInfo:
    id: str
    title: str
    meeting_type: str
    date: datetime
    participants: tuple[str, ...]
    summary: str


_SEGMENT_SQL = """
SELECT transcript_fts.rowid AS segment_id, transcript_fts.meeting_id AS meeting_id,
       -bm25(transcript_fts) AS score
FROM transcript_fts WHERE transcript_fts MATCH :q
ORDER BY bm25(transcript_fts) LIMIT :limit
"""
_MEETING_SQL = """
SELECT meeting_id, -bm25(meeting_fts) AS score
FROM meeting_fts WHERE meeting_fts MATCH :q
ORDER BY bm25(meeting_fts) LIMIT :limit
"""


class LibrarySearch:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def segment_hits(self, query: str, scope: SearchScope, *, limit: int) -> list[SegmentHit]:
        hits = (
            text(_SEGMENT_SQL)
            .bindparams(q=query, limit=limit * 4)
            .columns(segment_id=Integer, meeting_id=String, score=Float)
            .subquery("hits")
        )
        stmt = (
            select(hits.c.meeting_id, hits.c.segment_id, hits.c.score)
            .join(m.Meeting, m.Meeting.id == hits.c.meeting_id)
            .join(m.TranscriptSegment, m.TranscriptSegment.id == hits.c.segment_id)
            .where(m.TranscriptSegment.provider != GAP_PROVIDER)
            .order_by(hits.c.score.desc())
            .limit(limit)
        )
        async with self._db.session() as session:
            rows = await session.execute(_scoped(stmt, scope))
            return [SegmentHit(mid, int(sid), float(score)) for mid, sid, score in rows]

    async def meeting_hits(self, query: str, scope: SearchScope, *, limit: int) -> list[MeetingHit]:
        hits = (
            text(_MEETING_SQL)
            .bindparams(q=query, limit=limit * 4)
            .columns(meeting_id=String, score=Float)
            .subquery("hits")
        )
        stmt = (
            select(hits.c.meeting_id, hits.c.score)
            .join(m.Meeting, m.Meeting.id == hits.c.meeting_id)
            .order_by(hits.c.score.desc())
            .limit(limit)
        )
        async with self._db.session() as session:
            rows = await session.execute(_scoped(stmt, scope))
            return [MeetingHit(mid, float(score)) for mid, score in rows]

    async def meetings(self, ids: Sequence[str]) -> dict[str, MeetingInfo]:
        """Title, date, participants and the best summary of each meeting."""
        if not ids:
            return {}
        async with self._db.session() as session:
            meetings = list(await session.scalars(select(m.Meeting).where(m.Meeting.id.in_(ids))))
            people = await session.execute(
                select(m.Participant.meeting_id, m.Participant.display_name)
                .where(m.Participant.meeting_id.in_(ids))
                .order_by(m.Participant.id)
            )
            names: dict[str, list[str]] = {}
            for mid, name in people:
                names.setdefault(mid, []).append(name)
            summaries = await session.execute(
                select(m.MeetingSummary.meeting_id, m.MeetingSummary.kind, m.MeetingSummary.body_md)
                .where(m.MeetingSummary.meeting_id.in_(ids))
                .order_by(m.MeetingSummary.id)
            )
            best: dict[str, tuple[bool, str]] = {}
            for mid, kind, body in summaries:
                final = kind == "final"
                if final or not best.get(mid, (False, ""))[0]:
                    best[mid] = (final, body)
        return {
            row.id: MeetingInfo(
                id=row.id,
                title=row.title,
                meeting_type=row.meeting_type,
                date=row.started_at or row.created_at,
                participants=tuple(names.get(row.id, ())),
                summary=best.get(row.id, (False, row.summary_preview or ""))[1],
            )
            for row in meetings
        }

    async def transcript(self, meeting_id: str) -> list[tuple[SegmentRef, int]]:
        """Every spoken line of a meeting, in order (gaps and blank lines left out)."""
        async with self._db.session() as session:
            rows = await session.execute(
                select(
                    m.TranscriptSegment.id,
                    m.TranscriptSegment.speaker_label,
                    func.coalesce(m.TranscriptSegment.edited_text, m.TranscriptSegment.text),
                    m.TranscriptSegment.start_ms,
                )
                .where(
                    m.TranscriptSegment.meeting_id == meeting_id,
                    m.TranscriptSegment.provider != GAP_PROVIDER,
                )
                .order_by(m.TranscriptSegment.id)
            )
            return [
                (SegmentRef(sid, speaker, body), start)
                for sid, speaker, body, start in rows
                if body.strip()
            ]


def _scoped[*Ts](stmt: Select[*Ts], scope: SearchScope) -> Select[*Ts]:
    meeting_date = func.coalesce(m.Meeting.started_at, m.Meeting.created_at)
    query = stmt.where(m.Meeting.status.not_in([s.value for s in ACTIVE_STATUSES]))
    if scope.meeting_type is not None:
        query = query.where(m.Meeting.meeting_type == scope.meeting_type.value)
    if scope.start is not None:
        query = query.where(meeting_date >= literal(scope.start, m.UTCDateTime()))
    if scope.end is not None:
        query = query.where(meeting_date < literal(scope.end, m.UTCDateTime()))
    return query


# ---------------------------------------------------------------- helpers


async def _load(session: AsyncSession, thread_id: str) -> m.ChatThread:
    row = await session.get(m.ChatThread, thread_id)
    if row is None:
        raise NotFoundError("Conversation not found")
    return row


def _summary(row: m.ChatThread) -> ThreadSummary:
    return ThreadSummary(
        id=row.id,
        title=row.title,
        filters=ThreadFilters.model_validate(row.filters_json or {}),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _title_from(question: str) -> str:
    title = " ".join(question.split())
    if len(title) > THREAD_TITLE_CHARS:
        title = title[:THREAD_TITLE_CHARS].rstrip() + "…"
    return title or DEFAULT_THREAD_TITLE


async def _views(
    session: AsyncSession, rows: Iterable[m.ChatThreadMessage]
) -> list[LibraryMessageView]:
    """Resolve citations to meetings; citations of deleted meetings are dropped."""
    rows = list(rows)
    cited = {sid for row in rows for sid in (row.evidence_json or [])}
    lines: dict[int, tuple[str, int]] = {}
    meetings: dict[str, LibrarySource] = {}
    if cited:
        found = await session.execute(
            select(
                m.TranscriptSegment.id,
                m.TranscriptSegment.start_ms,
                m.Meeting.id,
                m.Meeting.title,
                func.coalesce(m.Meeting.started_at, m.Meeting.created_at, type_=m.UTCDateTime),
            )
            .join(m.Meeting, m.Meeting.id == m.TranscriptSegment.meeting_id)
            .where(m.TranscriptSegment.id.in_(cited))
        )
        for sid, start, mid, title, when in found:
            lines[sid] = (mid, start)
            meetings[mid] = LibrarySource(meeting_id=mid, title=title, date=when)
    views: list[LibraryMessageView] = []
    for row in rows:
        evidence = list(row.evidence_json or [])
        citations = [
            LibraryCitation(meeting_id=lines[sid][0], segment_id=sid, start_ms=lines[sid][1])
            for sid in evidence
            if sid in lines
        ]
        sources: list[LibrarySource] = []
        for citation in citations:
            if all(s.meeting_id != citation.meeting_id for s in sources):
                sources.append(meetings[citation.meeting_id])
        role: ChatRole = "assistant" if row.role == "assistant" else "user"
        views.append(
            LibraryMessageView(
                id=row.id,
                role=role,
                text=row.text,
                citations=citations,
                sources=sources,
                not_found=row.not_found,
                partial=row.partial,
                sources_deleted=len(citations) < len(evidence),
                created_at=row.created_at,
            )
        )
    return views
