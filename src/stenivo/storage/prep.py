"""Prep briefs (M16, D40): one row per meeting, deleted with it, never logged.

The row holds the related meetings the user left out, and the brief once one
is written. Discarding the brief keeps the exclusions.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from stenivo.domain.enums import MeetingStatus
from stenivo.domain.prep import Candidate, Person, PrepBriefView, PrepPointView
from stenivo.storage import models as m
from stenivo.storage.db import Database

FINISHED = (MeetingStatus.COMPLETED.value, MeetingStatus.NEEDS_ATTENTION.value)
_meeting_date = func.coalesce(m.Meeting.started_at, m.Meeting.created_at)


@dataclass(frozen=True)
class NewBrief:
    points: Sequence[PrepPointView]
    agenda: Sequence[str]
    removed: int
    related_ids: Sequence[str]
    model: str
    prompt_version: str


class PrepRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def candidates(
        self, *, not_id: str, since: datetime, before: datetime
    ) -> list[Candidate]:
        """Finished meetings in ``[since, before)``, with their participants."""
        stmt = (
            select(m.Meeting)
            .where(
                m.Meeting.status.in_(FINISHED),
                m.Meeting.id != not_id,
                _meeting_date >= literal(since, m.UTCDateTime()),
                _meeting_date < literal(before, m.UTCDateTime()),
            )
            .order_by(_meeting_date.desc())
        )
        async with self._db.session() as session:
            rows = list(await session.scalars(stmt))
            return [
                Candidate(
                    id=row.id,
                    title=row.title,
                    when=row.started_at or row.created_at,
                    people=[Person(p.display_name, p.email) for p in row.participants],
                )
                for row in rows
            ]

    async def excluded(self, meeting_id: str) -> list[str]:
        async with self._db.session() as session:
            row = await session.get(m.PrepBrief, meeting_id)
            return list(row.excluded_ids_json or []) if row else []

    async def set_excluded(self, meeting_id: str, other_id: str, excluded: bool) -> None:
        async with self._db.session() as session, session.begin():
            row = await _row(session, meeting_id)
            ids = [i for i in (row.excluded_ids_json or []) if i != other_id]
            if excluded:
                ids.append(other_id)
            row.excluded_ids_json = ids

    async def get(self, meeting_id: str) -> PrepBriefView | None:
        async with self._db.session() as session:
            row = await session.get(m.PrepBrief, meeting_id)
            return _view(row) if row else None

    async def put(self, meeting_id: str, brief: NewBrief) -> PrepBriefView:
        """Save a freshly written brief, replacing any earlier one."""
        async with self._db.session() as session, session.begin():
            row = await _row(session, meeting_id)
            row.points_json = [p.model_dump() for p in brief.points]
            row.agenda_json = list(brief.agenda)
            row.removed = brief.removed
            row.related_ids_json = list(brief.related_ids)
            row.model = brief.model
            row.prompt_version = brief.prompt_version
            row.created_at = m.utcnow()
            view = _view(row)
        if view is None:  # pragma: no cover - written just above
            raise RuntimeError("Prep brief was not saved")
        return view

    async def discard(self, meeting_id: str) -> None:
        """Remove the brief; the user's exclusions stay."""
        async with self._db.session() as session, session.begin():
            row = await session.get(m.PrepBrief, meeting_id)
            if row is None:
                return
            row.points_json = None
            row.agenda_json = None
            row.removed = 0
            row.related_ids_json = None
            row.model = None
            row.prompt_version = None
            row.created_at = None


async def _row(session: AsyncSession, meeting_id: str) -> m.PrepBrief:
    row = await session.get(m.PrepBrief, meeting_id)
    if row is None:
        row = m.PrepBrief(meeting_id=meeting_id, excluded_ids_json=[], removed=0)
        session.add(row)
    return row


def _view(row: m.PrepBrief) -> PrepBriefView | None:
    if row.points_json is None or row.created_at is None:
        return None
    return PrepBriefView(
        points=[PrepPointView.model_validate(p) for p in row.points_json],
        agenda=list(row.agenda_json or []),
        removed=row.removed,
        related_ids=list(row.related_ids_json or []),
        model=row.model,
        created_at=row.created_at,
    )
