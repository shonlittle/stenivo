"""Action items across meetings (M14): due dates, the query, repeats, the API."""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncIterator
from datetime import date, datetime
from pathlib import Path

import httpx
import pytest

from stenivo.config import Settings
from stenivo.domain.action_items import ActionItemQuery, DueGroup, StatusFilter
from stenivo.domain.enums import ActionStatus, MeetingType, NoteKind
from stenivo.domain.meeting import MeetingCreate
from stenivo.domain.notes import NoteCreate, NotePatch
from stenivo.notes.merge import MergePlan
from stenivo.notes.validate import NewNote, NoteChange
from stenivo.secrets import MemorySecretStore
from stenivo.services import Services
from stenivo.storage import db as dbmod

Auth = dict[str, str]

WED = date(2026, 12, 9)
TODAY = date(2026, 12, 10)  # Thursday: this week runs to Sunday 13 Dec


def local_noon(day: date) -> datetime:
    """Noon on ``day`` in the Mac's time zone, so the meeting's local day is ``day``."""
    return datetime(day.year, day.month, day.day, 12).astimezone()


@pytest.fixture
async def svc(settings: Settings) -> AsyncIterator[Services]:
    services = await Services.start(settings, MemorySecretStore())
    yield services
    await services.stop()


async def meeting(
    svc: Services,
    title: str,
    day: date = WED,
    meeting_type: MeetingType = MeetingType.GENERAL,
    *,
    started: bool = True,
) -> str:
    detail = await svc.meetings.create(
        MeetingCreate(title=title, meeting_type=meeting_type), default_template_id="general"
    )
    if started:
        await svc.session_store.transition(detail.id, "start")
        await svc.session_store.mark_started(detail.id, local_noon(day))
    return detail.id


async def ai_items(svc: Services, meeting_id: str, *notes: NewNote) -> None:
    await svc.notes_repo.apply(
        meeting_id,
        MergePlan(creates=list(notes)),
        rolling_summary="",
        last_segment_id=0,
        model="fake",
        prompt_version="test",
    )


def task(text: str, owner: str | None = None, due: str | None = None) -> NewNote:
    return NewNote(kind=NoteKind.ACTION_ITEM, text=text, evidence=(), owner=owner, due_text=due)


async def note_id(svc: Services, meeting_id: str, text: str) -> int:
    return next(i.id for i in await svc.notes_repo.items(meeting_id) if i.text == text)


def q(**kwargs: object) -> ActionItemQuery:
    return ActionItemQuery.model_validate({"today": TODAY, **kwargs})


# ------------------------------------------------------------- due dates


async def test_the_ai_due_text_becomes_a_date(svc: Services) -> None:
    mid = await meeting(svc, "Planning")
    await ai_items(
        svc, mid, task("Send the deck", "Dana", "by Friday"), task("Tidy up", due="soon")
    )
    items = {i.text: i for i in await svc.notes_repo.items(mid)}
    assert items["Send the deck"].due_date == date(2026, 12, 11)
    assert items["Tidy up"].due_date is None
    assert items["Tidy up"].due_text == "soon"


async def test_an_ai_change_to_the_due_text_re_reads_it(svc: Services) -> None:
    mid = await meeting(svc, "Planning")
    await ai_items(svc, mid, task("Send the deck", due="by Friday"))
    nid = await note_id(svc, mid, "Send the deck")
    await svc.notes_repo.apply(
        mid,
        MergePlan(changes=[NoteChange(id=nid, due_text="next week")]),
        rolling_summary="",
        last_segment_id=0,
        model="fake",
        prompt_version="test",
    )
    assert (await svc.notes_repo.items(mid))[0].due_date == date(2026, 12, 18)


async def test_user_edits_set_and_clear_the_date(svc: Services) -> None:
    mid = await meeting(svc, "Planning")
    await ai_items(svc, mid, task("Send the deck", due="by Friday"))
    nid = await note_id(svc, mid, "Send the deck")

    item = await svc.notes_repo.patch_item(mid, nid, NotePatch(due_text="tomorrow"))
    assert item.due_date == date(2026, 12, 10)  # re-read from the new text
    assert item.locked

    item = await svc.notes_repo.patch_item(mid, nid, NotePatch(due_date=date(2027, 1, 4)))
    assert item.due_date == date(2027, 1, 4)
    assert item.due_text == "tomorrow"  # the words as said stay

    item = await svc.notes_repo.patch_item(mid, nid, NotePatch(due_date=None))
    assert item.due_date is None

    # A later AI pass leaves the locked item's date alone.
    await ai_items(svc, mid, task("Something else", due="today"))
    assert (await svc.notes_repo.items(mid))[0].due_date is None


async def test_a_hand_added_item_reads_its_due_text(svc: Services) -> None:
    mid = await meeting(svc, "Planning")
    read = await svc.notes_repo.create_user_item(
        mid, NoteCreate(kind=NoteKind.ACTION_ITEM, text="Book a room", due_text="18 Dec")
    )
    assert read.due_date == date(2026, 12, 18)
    given = await svc.notes_repo.create_user_item(
        mid,
        NoteCreate(
            kind=NoteKind.ACTION_ITEM,
            text="Call back",
            due_text="18 Dec",
            due_date=date(2026, 12, 20),
        ),
    )
    assert given.due_date == date(2026, 12, 20)
    note = await svc.notes_repo.create_user_item(
        mid, NoteCreate(kind=NoteKind.DECISION, text="Ship it", due_text="Friday")
    )
    assert note.due_date is None  # only action items have due dates


# ------------------------------------------------------------------ query


async def seed(svc: Services) -> dict[str, str]:
    """Three meetings with action items, one draft and one deleted item."""
    ids = {
        "standup": await meeting(svc, "Stand-up", date(2026, 12, 7), MeetingType.STANDUP),
        "client": await meeting(svc, "Client call", WED, MeetingType.CLIENT_DISCOVERY),
        "one": await meeting(svc, "One-on-one", date(2026, 12, 10), MeetingType.ONE_ON_ONE),
        "draft": await meeting(svc, "Not started", started=False),
    }
    await ai_items(
        svc,
        ids["standup"],
        task("Fix the login bug", "Sam", "by Wednesday"),  # Mon 7 → Wed 9: overdue
        task("Update the wiki", None, None),
    )
    await ai_items(
        svc,
        ids["client"],
        task("Send the proposal", "Dana", "Friday"),  # Fri 11: this week
        task("Book the workshop", "Dana", "18 Dec"),  # later
    )
    await ai_items(svc, ids["one"], task("Prepare the review", "me", "next week"))  # Fri 18
    await svc.notes_repo.create_user_item(
        ids["draft"], NoteCreate(kind=NoteKind.ACTION_ITEM, text="Never listed")
    )
    gone = await svc.notes_repo.create_user_item(
        ids["client"], NoteCreate(kind=NoteKind.ACTION_ITEM, text="Deleted one")
    )
    await svc.notes_repo.delete_item(ids["client"], gone.id)
    return ids


async def test_lists_open_items_across_meetings_by_due_date(svc: Services) -> None:
    await seed(svc)
    page = await svc.action_items.list(q())
    assert [i.text for i in page.items] == [
        "Fix the login bug",
        "Send the proposal",
        "Prepare the review",  # Fri 18, newer meeting first among equal dates
        "Book the workshop",
        "Update the wiki",
    ]
    assert [i.due_group for i in page.items] == [
        DueGroup.OVERDUE,
        DueGroup.THIS_WEEK,
        DueGroup.LATER,
        DueGroup.LATER,
        DueGroup.NO_DATE,
    ]
    assert page.total == 5
    assert page.counts.model_dump() == {"overdue": 1, "this_week": 1, "later": 2, "no_date": 1}
    first = page.items[0]
    assert first.meeting.title == "Stand-up"
    assert first.meeting.meeting_type is MeetingType.STANDUP
    assert first.due_date == date(2026, 12, 9)


async def test_filters(svc: Services) -> None:
    ids = await seed(svc)

    async def texts(**kwargs: object) -> list[str]:
        return [i.text for i in (await svc.action_items.list(q(**kwargs))).items]

    assert await texts(owner="dana") == ["Send the proposal", "Book the workshop"]
    assert await texts(no_owner=True) == ["Update the wiki"]
    assert await texts(meeting_type="standup") == ["Fix the login bug", "Update the wiki"]
    assert await texts(date_from="2026-12-09", date_to="2026-12-09") == [
        "Send the proposal",
        "Book the workshop",
    ]
    assert await texts(q="PROPOSAL") == ["Send the proposal"]
    assert await texts(q="50%_") == []  # LIKE wildcards are literal
    assert await texts(due="later") == ["Prepare the review", "Book the workshop"]
    filtered = await svc.action_items.list(q(due="overdue"))
    assert filtered.total == 1
    assert filtered.counts.later == 2  # counts ignore the due filter

    nid = await note_id(svc, ids["standup"], "Fix the login bug")
    await svc.notes_repo.patch_item(ids["standup"], nid, NotePatch(status=ActionStatus.DONE))
    assert await texts(status="done") == ["Fix the login bug"]
    assert "Fix the login bug" not in await texts()
    assert len(await texts(status=StatusFilter.ALL)) == 5


async def test_pages(svc: Services) -> None:
    await seed(svc)
    page = await svc.action_items.list(q(limit=2, offset=2))
    assert [i.text for i in page.items] == ["Prepare the review", "Book the workshop"]
    assert page.total == 5


async def test_exact_repeats_show_once_under_the_newest(svc: Services) -> None:
    older = await meeting(svc, "Weekly 1", date(2026, 12, 2))
    newer = await meeting(svc, "Weekly 2", WED)
    await ai_items(svc, older, task("Send the budget.", "Dana"))
    await ai_items(svc, newer, task("send the  budget", "dana"), task("Send the budget", "Sam"))
    page = await svc.action_items.list(q())
    assert page.total == 2
    grouped = next(i for i in page.items if i.owner == "dana")
    assert grouped.meeting.title == "Weekly 2"
    assert [(r.meeting.title, r.status) for r in grouped.repeats] == [
        ("Weekly 1", ActionStatus.OPEN)
    ]
    sams = next(i for i in page.items if i.owner == "Sam")
    assert sams.repeats == []  # another owner is another task


async def test_owners_one_spelling_each(svc: Services) -> None:
    await seed(svc)
    extra = await meeting(svc, "Extra")
    await ai_items(svc, extra, task("Another", "DANA"))
    assert await svc.action_items.owners() == ["Dana", "me", "Sam"]


# -------------------------------------------------------------------- API


async def test_api_lists_and_ticks_through_the_notes_route(
    client: httpx.AsyncClient, auth: Auth, services: Services
) -> None:
    ids = await seed(services)
    resp = await client.get(
        "/api/action-items", params={"today": TODAY.isoformat(), "owner": "Dana"}, headers=auth
    )
    assert resp.status_code == 200
    body = resp.json()
    assert [i["text"] for i in body["items"]] == ["Send the proposal", "Book the workshop"]
    assert body["items"][0]["due_date"] == "2026-12-11"
    assert body["items"][0]["meeting"]["id"] == ids["client"]

    item = body["items"][0]
    resp = await client.patch(
        f"/api/meetings/{item['meeting']['id']}/notes/{item['id']}",
        json={"status": "done"},
        headers=auth,
    )
    assert resp.status_code == 200
    resp = await client.get("/api/action-items", params={"owner": "Dana"}, headers=auth)
    assert [i["text"] for i in resp.json()["items"]] == ["Book the workshop"]

    resp = await client.patch(
        f"/api/meetings/{item['meeting']['id']}/notes/{item['id']}",
        json={"due_date": "2027-01-04"},
        headers=auth,
    )
    assert resp.json()["due_date"] == "2027-01-04"

    resp = await client.get("/api/action-items/owners", headers=auth)
    assert resp.json() == ["Dana", "me", "Sam"]


async def test_api_rejects_bad_filters(client: httpx.AsyncClient, auth: Auth) -> None:
    for params in (
        {"date_from": "2026-12-10", "date_to": "2026-12-01"},
        {"status": "maybe"},
        {"limit": "0"},
        {"due": "someday"},
    ):
        resp = await client.get("/api/action-items", params=params, headers=auth)
        assert resp.status_code == 422, params


async def test_api_needs_the_token(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/action-items")).status_code == 401


# --------------------------------------------------------------- migration


def test_migration_fills_and_clears_existing_due_dates(tmp_path: Path) -> None:
    path = tmp_path / "stenivo.db"
    dbmod.upgrade(path, "0004")
    started = local_noon(WED).astimezone(tz=None).replace(tzinfo=None)
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO meetings (id, title, meeting_type, mode, status, language, created_at, "
            "updated_at, started_at, duration_ms, used_external_processing) VALUES "
            "('m1', 'Old', 'general', 'call', 'completed', 'en', ?, ?, ?, 0, 0)",
            (started.isoformat(sep=" "),) * 3,
        )
        for nid, kind, due in (
            (1, "action_item", "by Friday"),
            (2, "action_item", "soon"),
            (3, "decision", "Friday"),
        ):
            conn.execute(
                "INSERT INTO note_items (id, meeting_id, kind, text, origin, due_text, locked, "
                "deleted, revision, created_at, updated_at) VALUES "
                "(?, 'm1', ?, 'x', 'ai', ?, 0, 0, 1, '2026-12-09', '2026-12-09')",
                (nid, kind, due),
            )
    dbmod.upgrade(path)
    with sqlite3.connect(path) as conn:
        rows = dict(conn.execute("SELECT id, due_date FROM note_items").fetchall())
    assert rows == {1: "2026-12-11", 2: None, 3: None}
    dbmod.downgrade(path, "0004")
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT due_date FROM note_items WHERE id = 1").fetchone() == (None,)
