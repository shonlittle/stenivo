"""Notes items, evidence, rolling summary, revisions and the LLM usage ledger.

The notes engine reads its working set here and writes each pass in one
transaction, so a crash mid-pass leaves the previous notes intact.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import case, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from stenivo.domain.enums import ActionStatus, NoteKind, NoteOrigin, SummaryKind
from stenivo.domain.notes import NoteCreate, NoteItemView, NotePatch, NotesUsage
from stenivo.llm.base import Usage
from stenivo.notes.merge import MergePlan
from stenivo.notes.validate import SegmentRef
from stenivo.storage import models as m
from stenivo.storage.db import Database
from stenivo.storage.errors import NotFoundError
from stenivo.storage.meetings import reindex_meeting
from stenivo.storage.transcripts import GAP_PROVIDER

MAX_REVISIONS_KEPT = 200


@dataclass(frozen=True)
class Progress:
    rolling_summary: str = ""
    last_segment_id: int = 0


@dataclass(frozen=True)
class Window:
    segments: list[tuple[SegmentRef, int]]  # (segment, start_ms)
    last_id: int  # last segment consumed (gaps included)
    has_more: bool
    words: int


@dataclass(frozen=True)
class MeetingContext:
    template_id: str | None
    participants: list[str]


def count_words(text: str) -> int:
    return len(text.split())


class NotesRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    # ----------------------------------------------------------------- reads

    async def context(self, meeting_id: str) -> MeetingContext:
        async with self._db.session() as session:
            meeting = await session.get(m.Meeting, meeting_id)
            if meeting is None:
                raise NotFoundError("Meeting not found")
            names = await session.scalars(
                select(m.Participant.display_name)
                .where(m.Participant.meeting_id == meeting_id)
                .order_by(m.Participant.position)
            )
            return MeetingContext(template_id=meeting.template_id, participants=list(names))

    async def items(self, meeting_id: str) -> list[NoteItemView]:
        """All items, tombstones included (the engine needs them for dedupe)."""
        async with self._db.session() as session:
            return await _items(session, meeting_id)

    async def progress(self, meeting_id: str) -> Progress:
        async with self._db.session() as session:
            row = await _rolling(session, meeting_id)
            if row is None:
                return Progress()
            last = (row.structured_json or {}).get("last_segment_id", 0)
            return Progress(row.body_md, int(last) if isinstance(last, int) else 0)

    async def revision(self, meeting_id: str) -> int:
        async with self._db.session() as session:
            return await _revision(session, meeting_id)

    async def window(self, meeting_id: str, *, after_id: int, max_words: int) -> Window:
        """New final segments after ``after_id``, up to about ``max_words`` words."""
        async with self._db.session() as session:
            rows = (
                await session.execute(
                    select(
                        m.TranscriptSegment.id,
                        m.TranscriptSegment.speaker_label,
                        func.coalesce(m.TranscriptSegment.edited_text, m.TranscriptSegment.text),
                        m.TranscriptSegment.start_ms,
                        m.TranscriptSegment.provider,
                    )
                    .where(
                        m.TranscriptSegment.meeting_id == meeting_id,
                        m.TranscriptSegment.id > after_id,
                    )
                    .order_by(m.TranscriptSegment.id)
                    .limit(2000)
                )
            ).all()
        segments: list[tuple[SegmentRef, int]] = []
        words = 0
        last_id = after_id
        consumed = 0
        for seg_id, speaker, text, start_ms, provider in rows:
            if words >= max_words and segments:
                break
            consumed += 1
            last_id = seg_id
            if provider == GAP_PROVIDER or not text.strip():
                continue
            segments.append((SegmentRef(seg_id, speaker, text), start_ms))
            words += count_words(text)
        return Window(segments, last_id, has_more=consumed < len(rows), words=words)

    async def pending_words(self, meeting_id: str, *, after_id: int) -> int:
        async with self._db.session() as session:
            texts = await session.scalars(
                select(m.TranscriptSegment.text).where(
                    m.TranscriptSegment.meeting_id == meeting_id,
                    m.TranscriptSegment.id > after_id,
                    m.TranscriptSegment.provider != GAP_PROVIDER,
                )
            )
            return sum(count_words(t) for t in texts)

    async def segment_refs(self, meeting_id: str, ids: Iterable[int]) -> dict[int, SegmentRef]:
        wanted = sorted(set(ids))
        if not wanted:
            return {}
        async with self._db.session() as session:
            rows = await session.execute(
                select(
                    m.TranscriptSegment.id,
                    m.TranscriptSegment.speaker_label,
                    func.coalesce(m.TranscriptSegment.edited_text, m.TranscriptSegment.text),
                ).where(
                    m.TranscriptSegment.meeting_id == meeting_id,
                    m.TranscriptSegment.id.in_(wanted),
                    m.TranscriptSegment.provider != GAP_PROVIDER,
                )
            )
            return {sid: SegmentRef(sid, speaker, text) for sid, speaker, text in rows}

    # ---------------------------------------------------------------- writes

    async def apply(
        self,
        meeting_id: str,
        plan: MergePlan,
        *,
        rolling_summary: str,
        last_segment_id: int,
        model: str,
        prompt_version: str,
    ) -> int:
        """Write one AI pass atomically and return the new notes revision."""
        async with self._db.session() as session, session.begin():
            locked_ids = set(
                await session.scalars(
                    select(m.NoteItem.id).where(
                        m.NoteItem.meeting_id == meeting_id,
                        (m.NoteItem.locked.is_(True)) | (m.NoteItem.deleted.is_(True)),
                    )
                )
            )
            for change in plan.changes:
                if change.id in locked_ids:  # the user edited it while the call ran
                    continue
                values: dict[str, object] = {
                    k: v
                    for k, v in (
                        ("text", change.text),
                        ("owner", change.owner),
                        ("due_text", change.due_text),
                        ("status", change.status.value if change.status else None),
                        ("resolution", change.resolution),
                    )
                    if v is not None
                }
                await session.execute(
                    update(m.NoteItem)
                    .where(m.NoteItem.id == change.id, m.NoteItem.meeting_id == meeting_id)
                    .values(**values, revision=m.NoteItem.revision + 1)
                )
                await _add_evidence(session, change.id, change.add_evidence)
            for new in plan.creates:
                row = m.NoteItem(
                    meeting_id=meeting_id,
                    kind=new.kind.value,
                    text=new.text,
                    origin=NoteOrigin.AI.value,
                    status=ActionStatus.OPEN.value if new.kind is NoteKind.ACTION_ITEM else None,
                    owner=new.owner,
                    due_text=new.due_text,
                )
                session.add(row)
                await session.flush()
                await _add_evidence(session, row.id, new.evidence)

            rolling = await _rolling(session, meeting_id)
            structured = {"last_segment_id": last_segment_id}
            if rolling is None:
                session.add(
                    m.MeetingSummary(
                        meeting_id=meeting_id,
                        kind=SummaryKind.ROLLING.value,
                        body_md=rolling_summary,
                        structured_json=structured,
                        model=model,
                        prompt_version=prompt_version,
                    )
                )
            else:
                rolling.body_md = rolling_summary
                rolling.structured_json = structured
                rolling.model = model
                rolling.prompt_version = prompt_version

            revision = await _revision(session, meeting_id) + 1
            await session.flush()
            items = await _items(session, meeting_id)
            session.add(
                m.NotesRevision(
                    meeting_id=meeting_id,
                    revision=revision,
                    snapshot_json={
                        "items": [i.model_dump(mode="json") for i in items],
                        "rolling_summary": rolling_summary,
                        "last_segment_id": last_segment_id,
                    },
                )
            )
            await session.execute(
                delete(m.NotesRevision).where(
                    m.NotesRevision.meeting_id == meeting_id,
                    m.NotesRevision.revision <= revision - MAX_REVISIONS_KEPT,
                )
            )
        if plan.creates or plan.changes:
            await reindex_meeting(self._db, meeting_id)
        return revision

    async def advance(self, meeting_id: str, *, last_segment_id: int, rolling_summary: str) -> None:
        """Mark segments as processed when a pass found nothing to change."""
        async with self._db.session() as session, session.begin():
            rolling = await _rolling(session, meeting_id)
            if rolling is None:
                session.add(
                    m.MeetingSummary(
                        meeting_id=meeting_id,
                        kind=SummaryKind.ROLLING.value,
                        body_md=rolling_summary,
                        structured_json={"last_segment_id": last_segment_id},
                    )
                )
            else:
                rolling.body_md = rolling_summary or rolling.body_md
                rolling.structured_json = {"last_segment_id": last_segment_id}

    # ------------------------------------------------------------ user edits

    async def create_user_item(self, meeting_id: str, data: NoteCreate) -> NoteItemView:
        async with self._db.session() as session, session.begin():
            if await session.get(m.Meeting, meeting_id) is None:
                raise NotFoundError("Meeting not found")
            is_action = data.kind is NoteKind.ACTION_ITEM
            row = m.NoteItem(
                meeting_id=meeting_id,
                kind=data.kind.value,
                text=data.text,
                origin=NoteOrigin.USER.value,
                status=ActionStatus.OPEN.value if is_action else None,
                owner=data.owner or None if is_action else None,
                due_text=data.due_text or None if is_action else None,
                locked=True,
            )
            session.add(row)
            await session.flush()
            item_id = row.id
        await reindex_meeting(self._db, meeting_id)
        return await self._item(meeting_id, item_id)

    async def patch_item(self, meeting_id: str, item_id: int, patch: NotePatch) -> NoteItemView:
        values = patch.model_dump(exclude_unset=True)
        if "status" in values and values["status"] is not None:
            values["status"] = values["status"].value
        for key in ("owner", "due_text", "resolution"):
            if key in values and not values[key]:
                values[key] = None  # empty clears the field
        async with self._db.session() as session, session.begin():
            row = await session.get(m.NoteItem, item_id)
            if row is None or row.meeting_id != meeting_id or row.deleted:
                raise NotFoundError("Note not found")
            if row.kind != NoteKind.ACTION_ITEM:
                for key in ("owner", "due_text", "status"):
                    values.pop(key, None)
            for key, value in values.items():
                setattr(row, key, value)
            row.locked = True
            row.revision += 1
        await reindex_meeting(self._db, meeting_id)
        return await self._item(meeting_id, item_id)

    async def delete_item(self, meeting_id: str, item_id: int) -> None:
        """Tombstone: hidden, and the AI won't add it back."""
        async with self._db.session() as session, session.begin():
            row = await session.get(m.NoteItem, item_id)
            if row is None or row.meeting_id != meeting_id:
                raise NotFoundError("Note not found")
            row.deleted = True
            row.locked = True
            row.revision += 1
        await reindex_meeting(self._db, meeting_id)

    async def _item(self, meeting_id: str, item_id: int) -> NoteItemView:
        async with self._db.session() as session:
            for item in await _items(session, meeting_id, ids=[item_id]):
                return item
        raise NotFoundError("Note not found")


class LlmCallRepository:
    """Token and latency ledger. Never stores prompt or response content."""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def record(
        self,
        *,
        meeting_id: str | None,
        purpose: str,
        provider: str,
        is_local: bool,
        model: str,
        usage: Usage,
        latency_ms: int,
        status: str,
    ) -> None:
        async with self._db.session() as session, session.begin():
            session.add(
                m.LlmCall(
                    meeting_id=meeting_id,
                    purpose=purpose,
                    model=model,
                    input_tokens=usage.input_tokens + usage.cache_write_tokens,
                    output_tokens=usage.output_tokens,
                    cache_read_tokens=usage.cache_read_tokens,
                    latency_ms=latency_ms,
                    status=status,
                )
            )
            if meeting_id is not None:
                values: dict[str, object] = {"llm_provider": provider}
                if not is_local:
                    values["used_external_processing"] = True
                await session.execute(
                    update(m.Meeting).where(m.Meeting.id == meeting_id).values(values)
                )

    async def totals(self, meeting_id: str) -> NotesUsage:
        async with self._db.session() as session:
            row = (
                await session.execute(
                    select(
                        func.count(),
                        func.coalesce(func.sum(case((m.LlmCall.status != "ok", 1), else_=0)), 0),
                        func.coalesce(func.sum(m.LlmCall.input_tokens), 0),
                        func.coalesce(func.sum(m.LlmCall.output_tokens), 0),
                        func.coalesce(func.sum(m.LlmCall.cache_read_tokens), 0),
                    ).where(m.LlmCall.meeting_id == meeting_id)
                )
            ).one()
            last = (
                await session.execute(
                    select(m.LlmCall.input_tokens, m.LlmCall.output_tokens)
                    .where(m.LlmCall.meeting_id == meeting_id, m.LlmCall.status == "ok")
                    .order_by(m.LlmCall.id.desc())
                    .limit(1)
                )
            ).first()
        calls, failed, inp, out, cached = (int(v) for v in row)
        return NotesUsage(
            calls=calls,
            failed_calls=failed,
            input_tokens=inp,
            output_tokens=out,
            cache_read_tokens=cached,
            last_call_input_tokens=int(last[0]) if last else 0,
            last_call_output_tokens=int(last[1]) if last else 0,
        )


# --------------------------------------------------------------- helpers


async def _rolling(session: AsyncSession, meeting_id: str) -> m.MeetingSummary | None:
    return await session.scalar(
        select(m.MeetingSummary)
        .where(
            m.MeetingSummary.meeting_id == meeting_id,
            m.MeetingSummary.kind == SummaryKind.ROLLING.value,
        )
        .order_by(m.MeetingSummary.id.desc())
        .limit(1)
    )


async def _revision(session: AsyncSession, meeting_id: str) -> int:
    value = await session.scalar(
        select(func.max(m.NotesRevision.revision)).where(m.NotesRevision.meeting_id == meeting_id)
    )
    return int(value or 0)


async def _add_evidence(session: AsyncSession, note_id: int, segment_ids: Sequence[int]) -> None:
    if not segment_ids:
        return
    have = set(
        await session.scalars(
            select(m.NoteEvidence.segment_id).where(m.NoteEvidence.note_id == note_id)
        )
    )
    for segment_id in dict.fromkeys(segment_ids):
        if segment_id not in have:
            session.add(m.NoteEvidence(note_id=note_id, segment_id=segment_id))


async def _items(
    session: AsyncSession, meeting_id: str, *, ids: Sequence[int] | None = None
) -> list[NoteItemView]:
    query = select(m.NoteItem).where(m.NoteItem.meeting_id == meeting_id).order_by(m.NoteItem.id)
    if ids is not None:
        query = query.where(m.NoteItem.id.in_(ids))
    rows = list(await session.scalars(query))
    evidence: dict[int, list[int]] = {row.id: [] for row in rows}
    if rows:
        pairs = await session.execute(
            select(m.NoteEvidence.note_id, m.NoteEvidence.segment_id)
            .where(m.NoteEvidence.note_id.in_(list(evidence)))
            .order_by(m.NoteEvidence.segment_id)
        )
        for note_id, segment_id in pairs:
            evidence[note_id].append(segment_id)
    return [
        NoteItemView(
            id=row.id,
            kind=NoteKind(row.kind),
            text=row.text,
            origin=NoteOrigin(row.origin),
            status=ActionStatus(row.status) if row.status else None,
            owner=row.owner,
            due_text=row.due_text,
            resolution=row.resolution,
            locked=row.locked,
            deleted=row.deleted,
            evidence=evidence[row.id],
            revision=row.revision,
        )
        for row in rows
    ]
