"""Upcoming meetings from the calendar (M19): service, API and meetings made from events."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from stenivo.app import create_app
from stenivo.calendar import eventkit
from stenivo.calendar.fake import FakeCalendarSource, demo_events
from stenivo.calendar.service import CalendarService, local_zone
from stenivo.config import Settings
from stenivo.domain.calendar import CalendarInfo, RawAttendee, RawEvent
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides, Services

Auth = dict[str, str]
LA = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 12, 19, 17, 0, tzinfo=UTC)  # 09:00 in LA
SECRET_NOTES = "Agenda: layoffs. Dial-in code 424242"

CALENDARS = [CalendarInfo(id="work", title="Work"), CalendarInfo(id="home", title="Home")]


def events() -> list[RawEvent]:
    return [
        RawEvent(
            id="sync@1",
            calendar_id="work",
            title="Weekly sync",
            start=NOW - timedelta(minutes=5),
            end=NOW + timedelta(minutes=25),
            organizer=RawAttendee(name="Ada Park", email="ada@example.com"),
            attendees=[
                RawAttendee(name="Ada Park", email="ada@example.com"),
                RawAttendee(is_me=True, email="me@example.com"),
            ],
            notes=f"{SECRET_NOTES} https://acme.zoom.us/j/1?pwd=x",
        ),
        RawEvent(
            id="dentist@2",
            calendar_id="home",
            title="Dentist",
            start=NOW + timedelta(hours=3),
            end=NOW + timedelta(hours=4),
        ),
        RawEvent(
            id="party@3",
            calendar_id="home",
            title="Holiday",
            start=NOW,
            end=NOW + timedelta(days=1),
            all_day=True,
        ),
    ]


async def service(
    services: Services,
    source: FakeCalendarSource,
    *,
    enabled: bool = True,
    ids: tuple[str, ...] = (),
) -> CalendarService:
    await services.settings.update({"calendar_enabled": enabled, "calendar_ids": list(ids)})
    return CalendarService(source, services.settings, clock=lambda: NOW, zone=lambda: LA)


async def test_off_until_turned_on(services: Services) -> None:
    source = FakeCalendarSource(events, calendars=CALENDARS, status="granted")
    cal = await service(services, source, enabled=False)
    assert (await cal.upcoming()).model_dump() == {"events": [], "reason": "off"}
    assert source.reads == []


@pytest.mark.parametrize("status", ["not_asked", "denied", "restricted", "unavailable"])
async def test_without_access_nothing_is_read(services: Services, status: str) -> None:
    source = FakeCalendarSource(events, calendars=CALENDARS, status=status)  # type: ignore[arg-type]
    cal = await service(services, source)
    result = await cal.upcoming()
    assert result.events == []
    assert result.reason == status
    assert source.reads == []
    state = await cal.state()
    assert state.status == status
    assert state.calendars == []


async def test_asking_for_access(services: Services) -> None:
    source = FakeCalendarSource(events, calendars=CALENDARS)
    cal = await service(services, source)
    state = await cal.request_access()
    assert state.status == "granted"
    assert [c.id for c in state.calendars] == ["work", "home"]
    assert source.asked == 1

    denied = FakeCalendarSource(events, answer="denied")
    cal = await service(services, denied)
    assert (await cal.request_access()).status == "denied"
    assert (await cal.request_access()).status == "denied"  # macOS asks only once


async def test_upcoming_reads_the_window_and_shapes_events(
    services: Services, caplog: pytest.LogCaptureFixture
) -> None:
    source = FakeCalendarSource(events, calendars=CALENDARS, status="granted")
    cal = await service(services, source)
    caplog.set_level(logging.DEBUG)
    result = await cal.upcoming()
    assert result.reason is None
    assert [(e.title, e.day) for e in result.events] == [
        ("Weekly sync", "now"),
        ("Dentist", "today"),
    ]
    sync = result.events[0]
    assert sync.join_url == "https://acme.zoom.us/j/1?pwd=x"
    assert [(a.name, a.email) for a in sync.attendees] == [
        ("Ada Park", "ada@example.com"),
        ("Me", None),
    ]
    assert SECRET_NOTES not in result.model_dump_json()
    # Read from now to local midnight after tomorrow, every calendar.
    assert source.reads == [(NOW, datetime(2026, 12, 21, tzinfo=LA), None)]
    # Logs carry counts, never titles, people or notes.
    logged = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    for content in ("Weekly sync", "Dentist", "Ada", "layoffs", "zoom.us"):
        assert content not in logged


async def test_chosen_calendars_only(services: Services) -> None:
    source = FakeCalendarSource(events, calendars=CALENDARS, status="granted")
    cal = await service(services, source, ids=("home", "gone"))
    result = await cal.upcoming()
    assert [e.title for e in result.events] == ["Dentist"]
    assert source.reads[0][2] == ["home"]
    assert (await cal.state()).selected_ids == ["home", "gone"]


async def test_a_failed_read_is_an_empty_list(services: Services) -> None:
    source = FakeCalendarSource(events, calendars=CALENDARS, status="granted", fail=True)
    cal = await service(services, source)
    assert (await cal.upcoming()).model_dump() == {"events": [], "reason": "error"}


async def test_settings_validate_calendar_ids(services: Services) -> None:
    with pytest.raises(ValueError, match="calendar_ids"):
        await services.settings.update({"calendar_ids": [""]})
    with pytest.raises(ValueError, match="calendar_ids"):
        await services.settings.update({"calendar_ids": "work"})


def test_demo_events_offer_two() -> None:
    now = datetime.now(UTC)
    source = demo_events(lambda: now)
    from stenivo.domain.calendar import upcoming

    picked = upcoming(source, now, local_zone())
    assert [e.title for e in picked] == ["Team weekly sync", "Pricing review"]
    assert picked[0].day == "now"
    assert picked[0].join_url == "https://zoom.us/j/5550100?pwd=demo"
    assert picked[1].join_url == "https://meet.google.com/abc-defg-hij"


def test_local_zone_follows_tz(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TZ", "Europe/Berlin")
    assert str(local_zone()) == "Europe/Berlin"
    monkeypatch.setenv("TZ", "Not/AZone")
    assert local_zone() is not None


async def test_eventkit_missing_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    from stenivo.calendar.base import CalendarError

    monkeypatch.setattr(eventkit, "_eventkit", lambda: None)
    source = eventkit.EventKitCalendarSource()
    assert source.status() == "unavailable"
    assert await source.request_access() == "unavailable"
    with pytest.raises(CalendarError):
        await source.events(NOW, NOW + timedelta(hours=1), None)


# --- API ---------------------------------------------------------------------


@pytest.fixture
async def api(settings: Settings) -> AsyncIterator[tuple[httpx.AsyncClient, FakeCalendarSource]]:
    source = FakeCalendarSource(events, calendars=CALENDARS)
    app = create_app(
        settings, secret_store=MemorySecretStore(), overrides=Overrides(calendar_source=source)
    )
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as http,
    ):
        yield http, source


async def test_calendar_api(api: tuple[httpx.AsyncClient, FakeCalendarSource], auth: Auth) -> None:
    client, _source = api
    assert (await client.get("/api/calendar")).status_code == 401
    state = (await client.get("/api/calendar", headers=auth)).json()
    assert state == {"enabled": False, "status": "not_asked", "calendars": [], "selected_ids": []}
    assert (await client.get("/api/calendar/upcoming", headers=auth)).json()["reason"] == "off"

    saved = await client.patch("/api/settings", headers=auth, json={"calendar_enabled": True})
    assert saved.status_code == 200, saved.text
    upcoming = (await client.get("/api/calendar/upcoming", headers=auth)).json()
    assert upcoming["reason"] == "not_asked"

    granted = (await client.post("/api/calendar/access", headers=auth)).json()
    assert granted["status"] == "granted"
    assert granted["enabled"] is True
    assert [c["title"] for c in granted["calendars"]] == ["Work", "Home"]

    listed = (await client.get("/api/calendar/upcoming", headers=auth)).json()
    assert listed["reason"] is None
    assert all(e["title"] != "Holiday" for e in listed["events"])


async def test_create_meeting_from_event(
    api: tuple[httpx.AsyncClient, FakeCalendarSource], auth: Auth
) -> None:
    client, _ = api
    body = {
        "title": "Weekly sync",
        "participants": [
            {"display_name": "Ada Park", "email": "ada@example.com"},
            {"display_name": "Me"},
        ],
        "event": {
            "event_id": "sync@1",
            "start": "2026-12-19T09:00:00-08:00",
            "end": "2026-12-19T09:30:00-08:00",
            "join_url": "https://acme.zoom.us/j/1?pwd=x",
        },
    }
    created = await client.post("/api/meetings", headers=auth, json=body)
    assert created.status_code == 201, created.text
    detail = created.json()
    assert detail["title"] == "Weekly sync"
    assert detail["participants"][0]["email"] == "ada@example.com"
    assert detail["calendar_event_id"] == "sync@1"
    start = datetime.fromisoformat(detail["scheduled_start"])
    end = datetime.fromisoformat(detail["scheduled_end"])
    assert start == datetime(2026, 12, 19, 17, tzinfo=UTC)
    assert end == datetime(2026, 12, 19, 17, 30, tzinfo=UTC)
    assert detail["join_url"] == "https://acme.zoom.us/j/1?pwd=x"
    assert detail["manual_notes"] == ""  # nothing from the event notes

    got = (await client.get(f"/api/meetings/{detail['id']}", headers=auth)).json()
    assert got["join_url"] == detail["join_url"]

    plain = (await client.post("/api/meetings", headers=auth, json={"title": "Plain"})).json()
    assert plain["calendar_event_id"] is None
    assert plain["scheduled_start"] is None
    assert plain["join_url"] is None


@pytest.mark.parametrize(
    "event",
    [
        {"event_id": "x", "start": "2026-12-19T10:00:00Z", "end": "2026-12-19T10:00:00Z"},
        {"event_id": "x", "start": "2026-12-19T10:00:00", "end": "2026-12-19T11:00:00"},
        {"event_id": "", "start": "2026-12-19T10:00:00Z", "end": "2026-12-19T11:00:00Z"},
        {
            "event_id": "x",
            "start": "2026-12-19T10:00:00Z",
            "end": "2026-12-19T11:00:00Z",
            "join_url": "https://evil.example.com/zoom",
        },
        {
            "event_id": "x",
            "start": "2026-12-19T10:00:00Z",
            "end": "2026-12-19T11:00:00Z",
            "join_url": "javascript:alert(1)",
        },
        {
            "event_id": "x",
            "start": "2026-12-19T10:00:00Z",
            "end": "2026-12-19T11:00:00Z",
            "notes": "agenda",
        },
    ],
)
async def test_create_meeting_rejects_bad_events(
    api: tuple[httpx.AsyncClient, FakeCalendarSource], auth: Auth, event: dict[str, str]
) -> None:
    client, _ = api
    response = await client.post("/api/meetings", headers=auth, json={"event": event})
    assert response.status_code == 422
