"""Action items across meetings (M14): one query over ``note_items``.

There is no separate table: an action item is a note of kind ``action_item``,
so ticking it here or on its meeting changes the same row (through the notes
repository's edit path, which locks it against AI changes).
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import ColumnElement, Select, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from stenivo.domain.action_items import (
    ActionItem,
    ActionItemMeeting,
    ActionItemPage,
    ActionItemQuery,
    ActionItemRepeat,
    DueCounts,
    StatusFilter,
    due_group,
    repeat_key,
)
from stenivo.domain.enums import ActionStatus, MeetingStatus, MeetingType, NoteKind, NoteOrigin
from stenivo.storage import models as m
from stenivo.storage.db import Database

#: More matching items than this are not grouped or counted (a safety cap, not a page).
MAX_ROWS = 5000
MAX_SEARCH_WORDS = 12

_status = func.coalesce(m.NoteItem.status, ActionStatus.OPEN.value)
_meeting_date = func.coalesce(m.Meeting.started_at, m.Meeting.created_at)


class ActionItemRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def list(
        self, query: ActionItemQuery, *, statuses: Collection[MeetingStatus] | None = None
    ) -> ActionItemPage:
        """``statuses`` keeps items from meetings in these statuses only (M21)."""
        today = query.today or date.today()
        stmt = _filtered(_base(), query)
        if statuses is not None:
            stmt = stmt.where(m.Meeting.status.in_([s.value for s in statuses]))
        async with self._db.session() as session:
            rows = [
                (note, meeting) for note, meeting in await session.execute(stmt.limit(MAX_ROWS))
            ]
            evidence = await _evidence(session, [note.id for note, _ in rows])

        # Group exact repeats under the newest meeting's item (D31).
        groups: dict[tuple[str, str], list[ActionItem]] = {}
        for note, meeting in rows:  # newest meeting first
            item = _item(note, meeting, evidence.get(note.id, []), today)
            groups.setdefault(repeat_key(note.owner, note.text), []).append(item)
        items: list[ActionItem] = []
        for newest, *older in groups.values():
            newest.repeats = [
                ActionItemRepeat(note_id=i.id, status=i.status, meeting=i.meeting) for i in older
            ]
            items.append(newest)

        counts = DueCounts()
        for item in items:
            setattr(counts, item.due_group.value, getattr(counts, item.due_group.value) + 1)
        if query.due is not None:
            items = [i for i in items if i.due_group is query.due]
        items.sort(key=lambda i: (i.due_date is None, i.due_date or date.max))  # stable
        page = items[query.offset : query.offset + query.limit]
        return ActionItemPage(
            items=page, total=len(items), counts=counts, limit=query.limit, offset=query.offset
        )

    async def owners(self) -> list[str]:
        """Owners named on action items, for the filter: one entry per name
        ignoring case, spelled the way it is written most often."""
        stmt = (
            select(m.NoteItem.owner, func.count())
            .join(m.Meeting, m.Meeting.id == m.NoteItem.meeting_id)
            .where(*_visible(), m.NoteItem.owner.is_not(None))
            .group_by(m.NoteItem.owner)
        )
        async with self._db.session() as session:
            counted = [(n.strip(), c) for n, c in await session.execute(stmt) if n and n.strip()]
        best: dict[str, tuple[int, str]] = {}
        for name, count in counted:
            key = name.casefold()
            seen = best.get(key)
            if seen is None or (-count, name) < (-seen[0], seen[1]):
                best[key] = (count, name)
        return sorted((name for _, name in best.values()), key=lambda n: (n.casefold(), n))


def _visible() -> list[ColumnElement[bool]]:
    return [
        m.NoteItem.kind == NoteKind.ACTION_ITEM.value,
        m.NoteItem.deleted.is_(False),
        m.Meeting.status != MeetingStatus.DRAFT.value,  # D30: live and finished meetings
    ]


def _base() -> Select[m.NoteItem, m.Meeting]:
    return (
        select(m.NoteItem, m.Meeting)
        .join(m.Meeting, m.Meeting.id == m.NoteItem.meeting_id)
        .where(*_visible())
        .order_by(_meeting_date.desc(), m.NoteItem.id.desc())
    )


def _filtered(
    stmt: Select[m.NoteItem, m.Meeting], query: ActionItemQuery
) -> Select[m.NoteItem, m.Meeting]:
    if query.status is not StatusFilter.ALL:
        stmt = stmt.where(_status == query.status.value)
    if query.no_owner:
        stmt = stmt.where(or_(m.NoteItem.owner.is_(None), func.trim(m.NoteItem.owner) == ""))
    elif query.owner:
        stmt = stmt.where(func.lower(func.trim(m.NoteItem.owner)) == query.owner.lower())
    if query.meeting_type is not None:
        stmt = stmt.where(m.Meeting.meeting_type == query.meeting_type.value)
    if query.date_from is not None:
        stmt = stmt.where(
            _meeting_date >= literal(_local_midnight(query.date_from), m.UTCDateTime())
        )
    if query.date_to is not None:
        end = _local_midnight(query.date_to + timedelta(days=1))
        stmt = stmt.where(_meeting_date < literal(end, m.UTCDateTime()))
    for word in (query.q or "").split()[:MAX_SEARCH_WORDS]:
        stmt = stmt.where(m.NoteItem.text.ilike(f"%{_escape_like(word)}%", escape="\\"))
    return stmt


def _escape_like(word: str) -> str:
    return word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _local_midnight(day: date) -> datetime:
    return datetime.combine(day, time.min).astimezone().astimezone(UTC)


async def _evidence(session: AsyncSession, note_ids: Sequence[int]) -> dict[int, list[int]]:
    found: dict[int, list[int]] = {}
    for start in range(0, len(note_ids), 500):  # stay under SQLite's variable limit
        chunk = note_ids[start : start + 500]
        pairs = await session.execute(
            select(m.NoteEvidence.note_id, m.NoteEvidence.segment_id)
            .where(m.NoteEvidence.note_id.in_(chunk))
            .order_by(m.NoteEvidence.segment_id)
        )
        for note_id, segment_id in pairs:
            found.setdefault(note_id, []).append(segment_id)
    return found


def _item(note: m.NoteItem, meeting: m.Meeting, evidence: list[int], today: date) -> ActionItem:
    return ActionItem(
        id=note.id,
        text=note.text,
        status=ActionStatus(note.status or ActionStatus.OPEN.value),
        owner=note.owner,
        due_text=note.due_text,
        due_date=note.due_date,
        due_group=due_group(note.due_date, today),
        origin=NoteOrigin(note.origin),
        locked=note.locked,
        evidence=evidence,
        meeting=ActionItemMeeting(
            id=meeting.id,
            title=meeting.title,
            meeting_type=MeetingType(meeting.meeting_type),
            status=MeetingStatus(meeting.status),
            date=meeting.started_at or meeting.created_at,
        ),
    )
