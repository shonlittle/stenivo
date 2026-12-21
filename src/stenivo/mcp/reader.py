"""Reads for the MCP tools: access checks, finished meetings only, plain results.

Every call re-reads the user's settings (D60), so turning reading off in
Stenivo stops the next call. The storage repositories are reused on a
read-only connection (D58).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta

from stenivo.config import Settings
from stenivo.domain.action_items import ActionItemQuery, StatusFilter
from stenivo.domain.enums import NoteKind
from stenivo.domain.mcp_access import (
    FINISHED_STATUSES,
    NOT_FOUND_MESSAGE,
    OFF_MESSAGE,
    TRANSCRIPTS_OFF_MESSAGE,
    Access,
    access_from,
    is_finished,
)
from stenivo.domain.meeting import MeetingDetail, MeetingListItem, MeetingQuery, SortField
from stenivo.domain.notes import NoteItemView
from stenivo.domain.topics import topic_key
from stenivo.mcp.models import (
    ActionItemOut,
    ActionItemsResult,
    MeetingDoc,
    MeetingLink,
    MeetingRef,
    Note,
    Person,
    SearchResult,
    TopicMeetingOut,
    TopicOut,
    TopicResult,
    TopicsResult,
    TranscriptLine,
    TranscriptResult,
)
from stenivo.storage.action_items import ActionItemRepository
from stenivo.storage.db import Database
from stenivo.storage.errors import NotFoundError
from stenivo.storage.meetings import MeetingRepository
from stenivo.storage.notes import NotesRepository
from stenivo.storage.settings_store import SettingsStore
from stenivo.storage.topics import TopicRepository


class ReadError(Exception):
    """A refusal the client's model should read; ``code`` is what gets logged."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _local_midnight(day: date) -> datetime:
    return datetime.combine(day, time.min).astimezone().astimezone(UTC)


def clock(ms: int) -> str:
    seconds = max(ms, 0) // 1000
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


class MeetingReader:
    def __init__(self, db: Database, env: Settings) -> None:
        self._settings = SettingsStore(db, env)
        self._meetings = MeetingRepository(db, env.data_dir)  # data_dir is only for deletes
        self._notes = NotesRepository(db)
        self._actions = ActionItemRepository(db)
        self._topics = TopicRepository(db)
        self._base_url = f"http://{env.host}:{env.port}"

    # ------------------------------------------------------------- access

    async def access(self) -> Access:
        found = access_from((await self._settings.get()).values)
        if not found.enabled:
            raise ReadError("off", OFF_MESSAGE)
        return found

    async def _finished(self, meeting_id: str) -> MeetingDetail:
        try:
            detail = await self._meetings.get(meeting_id)
        except NotFoundError:
            raise ReadError("not_found", NOT_FOUND_MESSAGE) from None
        if not is_finished(detail.status):
            raise ReadError("not_found", NOT_FOUND_MESSAGE)
        return detail

    def _url(self, meeting_id: str) -> str:
        return f"{self._base_url}/meetings/{meeting_id}"

    # -------------------------------------------------------------- tools

    async def search(
        self,
        *,
        query: str | None,
        person: str | None,
        topic: str | None,
        date_from: date | None,
        date_to: date | None,
        limit: int,
        offset: int,
    ) -> SearchResult:
        await self.access()
        topic_id = await self._topic_id(topic) if topic else None
        q = MeetingQuery(
            q=query or None,
            topic_id=topic_id,
            date_from=_local_midnight(date_from) if date_from else None,
            date_to=(
                _local_midnight(date_to + timedelta(days=1)) - timedelta(microseconds=1)
                if date_to
                else None
            ),
            sort=None if query else SortField.STARTED_AT,
            limit=limit,
            offset=offset,
        )
        page = await self._meetings.list(q, statuses=FINISHED_STATUSES, person=person)
        end = offset + len(page.items)
        return SearchResult(
            meetings=[self._ref(item) for item in page.items],
            total=page.total,
            next_offset=end if end < page.total else None,
        )

    async def meeting(self, meeting_id: str) -> MeetingDoc:
        access = await self.access()
        detail = await self._finished(meeting_id)
        items = [i for i in await self._notes.items(meeting_id) if not i.deleted]
        summary = await self._notes.final_summary(meeting_id)
        topics, _scan = await self._topics.for_meeting(meeting_id)

        def kind(k: NoteKind) -> list[Note]:
            return _notes(items, k, lines=access.transcripts)

        return MeetingDoc(
            id=detail.id,
            title=detail.title,
            meeting_type=detail.meeting_type.value,
            date=detail.started_at or detail.created_at,
            ended_at=detail.ended_at,
            duration_minutes=round(detail.duration_ms / 60_000),
            participants=[
                Person(name=p.display_name, email=p.email, role=p.role) for p in detail.participants
            ],
            summary=summary.text if summary else detail.summary_preview,
            discussion_points=kind(NoteKind.DISCUSSION_POINT),
            decisions=kind(NoteKind.DECISION),
            action_items=kind(NoteKind.ACTION_ITEM),
            open_questions=kind(NoteKind.OPEN_QUESTION),
            risks=kind(NoteKind.RISK),
            follow_ups=kind(NoteKind.FOLLOW_UP),
            my_notes=detail.manual_notes,
            topics=[t.name for t in topics],
            transcript_available=access.transcripts,
            stenivo_url=self._url(detail.id),
        )

    async def transcript(self, meeting_id: str, *, after_line: int, limit: int) -> TranscriptResult:
        access = await self.access()
        if not access.transcripts:
            raise ReadError("transcripts_off", TRANSCRIPTS_OFF_MESSAGE)
        detail = await self._finished(meeting_id)
        page = await self._meetings.transcript(meeting_id, after_id=after_line, limit=limit)
        return TranscriptResult(
            meeting_id=detail.id,
            title=detail.title,
            lines=[
                TranscriptLine(
                    id=line.id,
                    at=clock(line.start_ms),
                    start_ms=line.start_ms,
                    speaker=line.speaker_name or line.speaker_label,
                    text=line.text,
                )
                for line in page.items
            ],
            next_after_line=page.next_after_id,
        )

    async def action_items(
        self, *, status: str, owner: str | None, limit: int, offset: int
    ) -> ActionItemsResult:
        await self.access()
        query = ActionItemQuery(
            status=StatusFilter(status), owner=owner or None, limit=limit, offset=offset
        )
        page = await self._actions.list(query, statuses=FINISHED_STATUSES)
        end = offset + len(page.items)
        return ActionItemsResult(
            items=[
                ActionItemOut(
                    id=item.id,
                    text=item.text,
                    status=item.status.value,
                    owner=item.owner,
                    due_date=item.due_date,
                    due_text=item.due_text,
                    meeting=MeetingLink(
                        id=item.meeting.id, title=item.meeting.title, date=item.meeting.date
                    ),
                )
                for item in page.items
            ],
            total=page.total,
            next_offset=end if end < page.total else None,
        )

    async def topics(self, *, limit: int) -> TopicsResult:
        await self.access()
        found = [t for t in await self._topics.summaries() if t.meetings > 0][:limit]
        return TopicsResult(
            topics=[
                TopicOut(
                    id=t.id,
                    name=t.name,
                    description=t.description,
                    meetings=t.meetings,
                    last_date=t.last_date,
                )
                for t in found
            ]
        )

    async def topic(self, topic_id: int) -> TopicResult:
        access = await self.access()
        try:
            topic = await self._topics.get(topic_id)
            linked = await self._topics.meetings(topic_id)
        except NotFoundError:
            raise ReadError("not_found", "No topic has this id. list_topics shows them.") from None
        meetings: list[TopicMeetingOut] = []
        for link in linked:
            try:
                detail = await self._finished(link.id)
                items = await self._notes.items(link.id)
            except (ReadError, NotFoundError):
                continue  # not finished, or deleted meanwhile
            cited = set(link.note_ids)
            notes = [i for i in items if i.id in cited and not i.deleted]
            meetings.append(
                TopicMeetingOut(
                    id=detail.id,
                    title=detail.title,
                    date=link.when,
                    decisions=_notes(notes, NoteKind.DECISION, lines=access.transcripts),
                    open_questions=_notes(notes, NoteKind.OPEN_QUESTION, lines=access.transcripts),
                    action_items=_notes(notes, NoteKind.ACTION_ITEM, lines=access.transcripts),
                )
            )
        return TopicResult(
            id=topic.id, name=topic.name, description=topic.description, meetings=meetings
        )

    # ------------------------------------------------------------ helpers

    async def _topic_id(self, name: str) -> int:
        topic_id = (await self._topics.keys()).get(topic_key(name))
        if topic_id is None:
            raise ReadError("unknown_topic", "No topic has this name. list_topics shows them.")
        return topic_id

    def _ref(self, item: MeetingListItem) -> MeetingRef:
        return MeetingRef(
            id=item.id,
            title=item.title,
            date=item.started_at or item.created_at,
            duration_minutes=round(item.duration_ms / 60_000),
            meeting_type=item.meeting_type.value,
            participants=item.participants,
            summary_preview=item.summary_preview,
            stenivo_url=self._url(item.id),
        )


def _notes(items: Sequence[NoteItemView], kind: NoteKind, *, lines: bool) -> list[Note]:
    return [
        Note(
            id=i.id,
            text=i.text,
            owner=i.owner,
            due_date=i.due_date,
            due_text=i.due_text,
            status=i.status.value if i.status else None,
            resolution=i.resolution,
            transcript_lines=list(i.evidence) if lines else [],
        )
        for i in items
        if i.kind is kind
    ]
