"""Recurring topics (M18, D44): topics, their meeting links and the scans.

Topic names and descriptions are meeting content: they are never logged.
A re-run replaces a meeting's AI links but keeps the user's own links and the
topics the user removed (``removed`` rows), so a removed topic stays removed.
Deleting a meeting removes its links and scan (cascade); a topic left with no
meetings stays until the user deletes it.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from stenivo.domain.enums import MeetingStatus
from stenivo.domain.topics import (
    CheckedTag,
    FailedScan,
    KnownTopic,
    MeetingTopicView,
    ScanView,
    TopicSource,
    TopicSummary,
    topic_key,
)
from stenivo.storage import models as m
from stenivo.storage.db import Database
from stenivo.storage.errors import ConflictError, NotFoundError

#: Meetings whose topics are looked for: those with a final summary.
TAGGABLE = (MeetingStatus.COMPLETED.value,)
_meeting_date = func.coalesce(m.Meeting.started_at, m.Meeting.created_at)


@dataclass(frozen=True)
class LinkedMeeting:
    id: str
    title: str
    when: datetime
    source: TopicSource
    note_ids: list[int]


@dataclass(frozen=True)
class UntaggedMeeting:
    id: str
    title: str


class TopicRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    # ---------------------------------------------------------------- reads

    async def known(self, limit: int) -> list[KnownTopic]:
        """The most recently used topics, for the model to reuse (D42)."""
        stmt = select(m.Topic).order_by(m.Topic.updated_at.desc(), m.Topic.id.desc()).limit(limit)
        async with self._db.session() as session:
            return [KnownTopic(t.id, t.name, t.description) for t in await session.scalars(stmt)]

    async def keys(self) -> dict[str, int]:
        """Every topic's key → its id (the oldest topic wins a tie)."""
        async with self._db.session() as session:
            return _keys(await session.scalars(select(m.Topic).order_by(m.Topic.id)))

    async def summaries(self) -> list[TopicSummary]:
        """Every topic with its number of meetings and its newest meeting's date."""
        stmt = (
            select(
                m.Topic,
                func.count(m.MeetingTopic.meeting_id),
                func.max(_meeting_date),
            )
            .outerjoin(
                m.MeetingTopic,
                (m.MeetingTopic.topic_id == m.Topic.id) & m.MeetingTopic.removed.is_(False),
            )
            .outerjoin(m.Meeting, m.Meeting.id == m.MeetingTopic.meeting_id)
            .group_by(m.Topic.id)
        )
        async with self._db.session() as session:
            rows = (await session.execute(stmt)).all()
        summaries = [
            TopicSummary(
                id=topic.id,
                name=topic.name,
                description=topic.description,
                meetings=count,
                last_date=_as_utc(last),
            )
            for topic, count, last in rows
        ]
        summaries.sort(key=lambda t: t.last_date.timestamp() if t.last_date else 0, reverse=True)
        return summaries

    async def get(self, topic_id: int) -> m.Topic:
        async with self._db.session() as session:
            return await _topic(session, topic_id)

    async def meetings(self, topic_id: int) -> list[LinkedMeeting]:
        """The topic's meetings, newest first, with the notes the tag cites."""
        stmt = (
            select(m.Meeting, m.MeetingTopic)
            .join(m.MeetingTopic, m.MeetingTopic.meeting_id == m.Meeting.id)
            .where(m.MeetingTopic.topic_id == topic_id, m.MeetingTopic.removed.is_(False))
            .order_by(_meeting_date.desc(), m.Meeting.id)
        )
        async with self._db.session() as session:
            await _topic(session, topic_id)
            rows = (await session.execute(stmt)).all()
            return [
                LinkedMeeting(
                    id=meeting.id,
                    title=meeting.title,
                    when=meeting.started_at or meeting.created_at,
                    source="user" if link.source == "user" else "ai",
                    note_ids=list(link.note_ids_json or []),
                )
                for meeting, link in rows
            ]

    async def for_meeting(self, meeting_id: str) -> tuple[list[MeetingTopicView], ScanView | None]:
        stmt = (
            select(m.Topic, m.MeetingTopic.source)
            .join(m.MeetingTopic, m.MeetingTopic.topic_id == m.Topic.id)
            .where(m.MeetingTopic.meeting_id == meeting_id, m.MeetingTopic.removed.is_(False))
            .order_by(m.MeetingTopic.created_at, m.Topic.id)
        )
        async with self._db.session() as session:
            await _meeting(session, meeting_id)
            rows = (await session.execute(stmt)).all()
            scan = await session.get(m.TopicScan, meeting_id)
            return (
                [
                    MeetingTopicView(
                        id=topic.id, name=topic.name, source="user" if source == "user" else "ai"
                    )
                    for topic, source in rows
                ],
                _scan_view(scan) if scan else None,
            )

    async def untagged(self, limit: int | None = None) -> list[UntaggedMeeting]:
        """Finished meetings never scanned, oldest first (D43)."""
        stmt = (
            select(m.Meeting.id, m.Meeting.title)
            .outerjoin(m.TopicScan, m.TopicScan.meeting_id == m.Meeting.id)
            .where(m.Meeting.status.in_(TAGGABLE), m.TopicScan.meeting_id.is_(None))
            .order_by(_meeting_date.asc(), m.Meeting.id)
        )
        if limit is not None:
            stmt = stmt.limit(limit)
        async with self._db.session() as session:
            return [UntaggedMeeting(id, title) for id, title in (await session.execute(stmt)).all()]

    async def count_untagged(self) -> int:
        stmt = (
            select(func.count())
            .select_from(m.Meeting)
            .outerjoin(m.TopicScan, m.TopicScan.meeting_id == m.Meeting.id)
            .where(m.Meeting.status.in_(TAGGABLE), m.TopicScan.meeting_id.is_(None))
        )
        async with self._db.session() as session:
            return await session.scalar(stmt) or 0

    async def failed(self) -> list[FailedScan]:
        stmt = (
            select(m.TopicScan, m.Meeting.title)
            .join(m.Meeting, m.Meeting.id == m.TopicScan.meeting_id)
            .where(m.TopicScan.status == "failed")
            .order_by(m.TopicScan.scanned_at.desc())
        )
        async with self._db.session() as session:
            return [
                FailedScan(
                    meeting_id=scan.meeting_id,
                    meeting_title=title,
                    error=scan.error,
                    scanned_at=scan.scanned_at,
                )
                for scan, title in (await session.execute(stmt)).all()
            ]

    # --------------------------------------------------------------- writes

    async def apply_scan(
        self,
        meeting_id: str,
        tags: Sequence[CheckedTag],
        *,
        model: str | None,
        prompt_version: str | None,
    ) -> None:
        """Replace the meeting's AI links with ``tags``; keep user links and removals."""
        async with self._db.session() as session, session.begin():
            await _meeting(session, meeting_id)
            links = {
                link.topic_id: link
                for link in await session.scalars(
                    select(m.MeetingTopic).where(m.MeetingTopic.meeting_id == meeting_id)
                )
            }
            for link in links.values():
                if link.source == "ai" and not link.removed:
                    await session.delete(link)
            await session.flush()
            keys = _keys(await session.scalars(select(m.Topic).order_by(m.Topic.id)))
            now = m.utcnow()
            added: set[int] = set()
            for tag in tags:
                topic = await _resolve(session, tag, keys, now)
                link = links.get(topic.id)
                if topic.id in added or (
                    link is not None and (link.removed or link.source == "user")
                ):
                    continue  # the user's choice wins
                added.add(topic.id)
                session.add(
                    m.MeetingTopic(
                        meeting_id=meeting_id,
                        topic_id=topic.id,
                        note_ids_json=list(tag.note_ids),
                        source="ai",
                        removed=False,
                        created_at=now,
                    )
                )
                topic.updated_at = now
            await _put_scan(session, meeting_id, "done", None, model, prompt_version)

    async def record_failure(self, meeting_id: str, code: str, model: str | None) -> None:
        """A failed scan, shown on the Topics page with Retry. Links stay as they were."""
        async with self._db.session() as session, session.begin():
            await _meeting(session, meeting_id)
            await _put_scan(session, meeting_id, "failed", code[:32], model, None)

    async def update(self, topic_id: int, *, name: str | None, description: str | None) -> None:
        async with self._db.session() as session, session.begin():
            topic = await _topic(session, topic_id)
            if name is not None:
                key = topic_key(name)
                if not key:
                    raise ConflictError("A topic name needs at least one letter or number.")
                other = _keys(
                    await session.scalars(select(m.Topic).where(m.Topic.id != topic_id))
                ).get(key)
                if other is not None:
                    raise ConflictError("Another topic already has this name. Merge them instead.")
                topic.name = name
            if description is not None:
                topic.description = description
            topic.updated_at = m.utcnow()

    async def merge(self, topic_id: int, into_id: int) -> None:
        """Move ``topic_id``'s meetings to ``into_id`` and delete it."""
        if topic_id == into_id:
            raise ConflictError("Choose a different topic to merge into.")
        async with self._db.session() as session, session.begin():
            source = await _topic(session, topic_id)
            target = await _topic(session, into_id)
            existing = {
                link.meeting_id: link
                for link in await session.scalars(
                    select(m.MeetingTopic).where(m.MeetingTopic.topic_id == into_id)
                )
            }
            moving = list(
                await session.scalars(
                    select(m.MeetingTopic).where(m.MeetingTopic.topic_id == topic_id)
                )
            )
            for link in moving:
                kept = existing.get(link.meeting_id)
                if kept is None:
                    session.add(
                        m.MeetingTopic(
                            meeting_id=link.meeting_id,
                            topic_id=into_id,
                            note_ids_json=list(link.note_ids_json or []),
                            source=link.source,
                            removed=link.removed,
                            created_at=link.created_at,
                        )
                    )
                elif not link.removed:
                    both: list[int] = [*(kept.note_ids_json or []), *(link.note_ids_json or [])]
                    kept.note_ids_json = list(dict.fromkeys(both))
                    if kept.removed:
                        # The meeting still had the merged topic: it keeps it under the new name.
                        kept.removed = False
                        kept.source = link.source
            if not target.description and source.description:
                target.description = source.description
            target.updated_at = m.utcnow()
            await session.flush()
            await session.execute(delete(m.Topic).where(m.Topic.id == topic_id))

    async def delete(self, topic_id: int) -> None:
        async with self._db.session() as session, session.begin():
            await _topic(session, topic_id)
            await session.execute(delete(m.Topic).where(m.Topic.id == topic_id))

    async def set_for_meeting(
        self, meeting_id: str, topic_ids: Sequence[int], new_names: Sequence[str]
    ) -> None:
        """The user's choice of topics for a meeting (D44)."""
        async with self._db.session() as session, session.begin():
            await _meeting(session, meeting_id)
            for topic_id in topic_ids:
                await _topic(session, topic_id)
            links = {
                link.topic_id: link
                for link in await session.scalars(
                    select(m.MeetingTopic).where(m.MeetingTopic.meeting_id == meeting_id)
                )
            }
            keys = _keys(await session.scalars(select(m.Topic).order_by(m.Topic.id)))
            now = m.utcnow()
            wanted = list(dict.fromkeys(topic_ids))
            for name in new_names:
                topic = await _resolve(session, CheckedTag(None, name, "", []), keys, now)
                if topic.id not in wanted:
                    wanted.append(topic.id)
            for topic_id, link in links.items():
                if topic_id not in wanted and not link.removed:
                    link.removed = True
            for topic_id in wanted:
                link = links.get(topic_id)
                if link is None:
                    session.add(
                        m.MeetingTopic(
                            meeting_id=meeting_id,
                            topic_id=topic_id,
                            note_ids_json=[],
                            source="user",
                            removed=False,
                            created_at=now,
                        )
                    )
                elif link.removed:
                    link.removed = False
                    link.source = "user"


def _as_utc(value: object) -> datetime | None:
    """An aggregate's date: SQLite may hand it back naive or as text."""
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _keys(topics: Iterable[m.Topic]) -> dict[str, int]:
    keys: dict[str, int] = {}
    for topic in topics:
        keys.setdefault(topic_key(topic.name), topic.id)
    keys.pop("", None)
    return keys


async def _resolve(
    session: AsyncSession, tag: CheckedTag, keys: dict[str, int], now: datetime
) -> m.Topic:
    """The tag's topic: the one it names, one with the same key, or a new one."""
    topic_id = tag.topic_id if tag.topic_id is not None else keys.get(topic_key(tag.name))
    if topic_id is not None:
        topic = await session.get(m.Topic, topic_id)
        if topic is not None:
            return topic
    topic = m.Topic(name=tag.name, description=tag.description, created_at=now, updated_at=now)
    session.add(topic)
    await session.flush()
    keys[topic_key(tag.name)] = topic.id
    return topic


async def _put_scan(
    session: AsyncSession,
    meeting_id: str,
    status: str,
    error: str | None,
    model: str | None,
    prompt_version: str | None,
) -> None:
    scan = await session.get(m.TopicScan, meeting_id)
    if scan is None:
        scan = m.TopicScan(meeting_id=meeting_id)
        session.add(scan)
    scan.status = status
    scan.error = error
    scan.model = model
    scan.prompt_version = prompt_version
    scan.scanned_at = m.utcnow()


def _scan_view(scan: m.TopicScan) -> ScanView:
    return ScanView(
        status="failed" if scan.status == "failed" else "done",
        error=scan.error,
        scanned_at=scan.scanned_at,
    )


async def _topic(session: AsyncSession, topic_id: int) -> m.Topic:
    topic = await session.get(m.Topic, topic_id)
    if topic is None:
        raise NotFoundError(f"Topic {topic_id} not found")
    return topic


async def _meeting(session: AsyncSession, meeting_id: str) -> m.Meeting:
    meeting = await session.get(m.Meeting, meeting_id)
    if meeting is None:
        raise NotFoundError(f"Meeting {meeting_id} not found")
    return meeting
