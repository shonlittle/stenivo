from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text

from stenivo.config import Settings
from stenivo.domain.enums import MeetingStatus, MeetingType, RecordingMode
from stenivo.domain.meeting import (
    MeetingCreate,
    MeetingQuery,
    MeetingUpdate,
    ParticipantEdit,
    ParticipantIn,
    SortField,
    SortOrder,
)
from stenivo.services import Services
from stenivo.storage import models as m
from stenivo.storage.errors import ConflictError, InvalidReferenceError, NotFoundError
from stenivo.storage.meetings import default_title
from tests.helpers import add_everything, add_segments, set_status


async def create(services: Services, **fields: object) -> str:
    meeting = await services.meetings.create(
        MeetingCreate.model_validate(fields), default_template_id="general"
    )
    return meeting.id


async def search(services: Services, q: str, **fields: object) -> list[str]:
    page = await services.meetings.list(MeetingQuery.model_validate({"q": q, **fields}))
    return [item.title for item in page.items]


# ------------------------------------------------------------------- create


async def test_create_defaults(services: Services) -> None:
    detail = await services.meetings.create(MeetingCreate(), default_template_id="general")
    assert detail.status is MeetingStatus.DRAFT
    assert detail.mode is RecordingMode.VIRTUAL
    assert detail.meeting_type is MeetingType.GENERAL
    assert detail.template_id == "general"
    assert detail.title.startswith("Meeting ")
    assert detail.manual_notes == ""
    assert detail.counts.transcript_segments == 0
    assert detail.created_at.tzinfo is not None


def test_default_title_format() -> None:
    when = datetime(2026, 12, 3, 9, 5, tzinfo=UTC)
    assert re.fullmatch(
        r"Meeting [A-Z][a-z]{2} \d{1,2}, \d{4} \d{1,2}:\d{2} (AM|PM)", default_title(when)
    )


async def test_create_with_participants_keeps_order(services: Services) -> None:
    detail = await services.meetings.create(
        MeetingCreate(
            title="Kickoff",
            participants=[ParticipantIn(display_name="Zoe"), ParticipantIn(display_name="Adam")],
        ),
        default_template_id="general",
    )
    assert [p.display_name for p in detail.participants] == ["Zoe", "Adam"]


async def test_unknown_template_rejected(services: Services) -> None:
    with pytest.raises(InvalidReferenceError):
        await create(services, template_id="nope")


async def test_get_missing_meeting(services: Services) -> None:
    with pytest.raises(NotFoundError):
        await services.meetings.get("missing")


# ------------------------------------------------------------------- update


async def test_update_title_type_and_replace_participants(services: Services) -> None:
    meeting_id = await create(services, title="Old", participants=[{"display_name": "A"}])
    detail = await services.meetings.update(
        meeting_id,
        MeetingUpdate(
            title="New",
            meeting_type=MeetingType.STANDUP,
            participants=[ParticipantEdit(display_name="B"), ParticipantEdit(display_name="C")],
        ),
    )
    assert detail.title == "New"
    assert detail.meeting_type is MeetingType.STANDUP
    assert [p.display_name for p in detail.participants] == ["B", "C"]
    async with services.db.session() as session:
        assert await session.scalar(select(func.count()).select_from(m.Participant)) == 2


async def test_partial_update_leaves_other_fields(services: Services) -> None:
    meeting_id = await create(services, title="Keep", participants=[{"display_name": "A"}])
    detail = await services.meetings.update(
        meeting_id, MeetingUpdate(meeting_type=MeetingType.STANDUP)
    )
    assert detail.title == "Keep"
    assert [p.display_name for p in detail.participants] == ["A"]


async def test_mode_locked_after_recording_started(services: Services) -> None:
    meeting_id = await create(services)
    await set_status(services.db, meeting_id, MeetingStatus.COMPLETED)
    with pytest.raises(ConflictError):
        await services.meetings.update(meeting_id, MeetingUpdate(mode=RecordingMode.IN_PERSON))
    # Same mode is not a change.
    await services.meetings.update(meeting_id, MeetingUpdate(mode=RecordingMode.VIRTUAL))


async def test_manual_notes_round_trip(services: Services) -> None:
    meeting_id = await create(services)
    await services.meetings.set_manual_notes(meeting_id, "- remember the budget")
    assert (await services.meetings.get(meeting_id)).manual_notes == "- remember the budget"


# -------------------------------------------------------------- list / sort


async def test_list_sort_filter_paginate(services: Services) -> None:
    base = datetime(2026, 1, 1, tzinfo=UTC)
    for i, (title, kind, minutes) in enumerate(
        [("Bravo", "general", 30), ("alpha", "standup", 10), ("Charlie", "general", 60)]
    ):
        meeting_id = await create(services, title=title, meeting_type=kind)
        await set_status(
            services.db,
            meeting_id,
            MeetingStatus.COMPLETED,
            started_at=base + timedelta(days=i),
            duration_ms=minutes * 60_000,
        )

    async def titles(**q: object) -> list[str]:
        page = await services.meetings.list(MeetingQuery.model_validate(q))
        return [item.title for item in page.items]

    assert await titles(sort=SortField.TITLE, order=SortOrder.ASC) == ["alpha", "Bravo", "Charlie"]
    assert await titles(sort=SortField.DURATION) == ["Charlie", "Bravo", "alpha"]
    assert await titles(sort=SortField.STARTED_AT, order="asc") == ["Bravo", "alpha", "Charlie"]
    assert await titles(meeting_type="standup") == ["alpha"]
    assert await titles(
        date_from=base + timedelta(hours=12), date_to=base + timedelta(days=1, hours=1)
    ) == ["alpha"]

    page = await services.meetings.list(
        MeetingQuery(sort=SortField.TITLE, order=SortOrder.ASC, limit=2, offset=1)
    )
    assert page.total == 3
    assert [i.title for i in page.items] == ["Bravo", "Charlie"]


# ------------------------------------------------------------------- search


async def test_search_across_title_participants_notes_and_transcript(
    services: Services,
) -> None:
    await create(services, title="Quarterly roadmap review")
    await create(services, title="Hiring sync", participants=[{"display_name": "Priya Raman"}])
    notes_id = await create(services, title="Vendor call")
    await services.meetings.set_manual_notes(notes_id, "Ask about kubernetes pricing")
    transcript_id = await create(services, title="Standup")
    await add_segments(services.db, transcript_id, "the migration to postgres slipped a week")

    assert await search(services, "roadmap") == ["Quarterly roadmap review"]
    assert await search(services, "priya") == ["Hiring sync"]
    assert await search(services, "kubernetes") == ["Vendor call"]
    assert await search(services, "postgres") == ["Standup"]
    assert await search(services, "postg") == ["Standup"]  # prefix match
    assert await search(services, "migrations") == ["Standup"]  # porter stemming
    assert await search(services, "nonexistent") == []


async def test_search_prefers_title_hits_over_transcript_hits(services: Services) -> None:
    transcript_id = await create(services, title="Weekly sync")
    await add_segments(services.db, transcript_id, "budget budget budget")
    await create(services, title="Budget planning")
    assert await search(services, "budget") == ["Budget planning", "Weekly sync"]


async def test_search_requires_all_words_and_combines_with_filters(services: Services) -> None:
    await create(services, title="Design review api", meeting_type="technical")
    await create(services, title="Design review ui", meeting_type="general")
    assert await search(services, "design api") == ["Design review api"]
    assert await search(services, "design", meeting_type="general") == ["Design review ui"]


@pytest.mark.parametrize("q", ['"', "NEAR(", "title:x", "*", "a OR", "-", "'); DROP TABLE x;--"])
async def test_search_never_errors_on_hostile_input(services: Services, q: str) -> None:
    await create(services, title="Anything")
    await services.meetings.list(MeetingQuery(q=q))


async def test_search_index_follows_edits(services: Services) -> None:
    meeting_id = await create(services, title="Draft name")
    await services.meetings.update(meeting_id, MeetingUpdate(title="Final name"))
    assert await search(services, "draft") == []
    assert await search(services, "final") == ["Final name"]
    [segment] = await add_segments(services.db, meeting_id, "teh typo")
    async with services.db.session() as session, session.begin():
        row = await session.get(m.TranscriptSegment, segment)
        assert row is not None
        row.edited_text = "the corrected text"
    assert await search(services, "corrected") == ["Final name"]
    assert await search(services, "teh") == []


# ----------------------------------------------------------------- transcript


async def test_transcript_pagination(services: Services) -> None:
    meeting_id = await create(services)
    await add_segments(services.db, meeting_id, *(f"line {i}" for i in range(5)))
    first = await services.meetings.transcript(meeting_id, after_id=0, limit=3)
    assert [s.text for s in first.items] == ["line 0", "line 1", "line 2"]
    assert first.next_after_id is not None
    rest = await services.meetings.transcript(meeting_id, after_id=first.next_after_id, limit=3)
    assert [s.text for s in rest.items] == ["line 3", "line 4"]
    assert rest.next_after_id is None


# ------------------------------------------------------------------- delete


async def test_delete_removes_every_trace(services: Services, settings: Settings) -> None:
    keep_id = await create(services, title="Keep me")
    await add_segments(services.db, keep_id, "keep this transcript")
    meeting_id = await create(services, title="Delete me", participants=[{"display_name": "X"}])
    await services.meetings.set_manual_notes(meeting_id, "private notes")
    audio = await add_everything(services.db, settings.data_dir, meeting_id)

    await services.meetings.delete(meeting_id)

    assert not audio.exists()
    async with services.db.session() as session:
        for table in m.Base.metadata.sorted_tables:
            if "meeting_id" in table.c:
                count = await session.scalar(
                    select(func.count()).select_from(table).where(table.c.meeting_id == meeting_id)
                )
                assert count == 0, table.name
        assert await session.scalar(select(func.count()).select_from(m.NoteEvidence)) == 0
        for fts in ("meeting_fts", "transcript_fts"):
            leftover = await session.scalar(
                text(f"SELECT count(*) FROM {fts} WHERE meeting_id = :id").bindparams(  # noqa: S608
                    id=meeting_id
                )
            )
            assert leftover == 0, fts
    assert await search(services, "keep") == ["Keep me"]
    with pytest.raises(NotFoundError):
        await services.meetings.get(meeting_id)


@pytest.mark.parametrize("status", [MeetingStatus.RECORDING, MeetingStatus.PAUSED])
async def test_cannot_delete_while_recording(services: Services, status: MeetingStatus) -> None:
    meeting_id = await create(services)
    await set_status(services.db, meeting_id, status)
    with pytest.raises(ConflictError):
        await services.meetings.delete(meeting_id)


async def test_delete_never_touches_files_outside_data_dir(
    services: Services, settings: Settings, tmp_path_factory: pytest.TempPathFactory
) -> None:
    outside = tmp_path_factory.mktemp("outside") / "precious.txt"
    outside.write_text("do not delete")
    meeting_id = await create(services)
    async with services.db.session() as session, session.begin():
        session.add(
            m.AudioFile(meeting_id=meeting_id, source="mic", path=str(outside), codec="flac")
        )
    await services.meetings.delete(meeting_id)
    assert outside.exists()
