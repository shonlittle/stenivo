"""Start reminders from the calendar (M20): service, recording and API."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from stenivo.app import create_app
from stenivo.calendar.fake import FakeCalendarSource, demo_source
from stenivo.calendar.reminders import ReminderService, _until_next_minute
from stenivo.calendar.service import CalendarService
from stenivo.config import Settings
from stenivo.domain.calendar import CalendarLink, RawAttendee, RawEvent
from stenivo.domain.enums import MeetingStatus
from stenivo.domain.meeting import MeetingCreate, MeetingQuery
from stenivo.domain.session import StartRequest
from stenivo.llm.fake import DemoLLMProvider
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides, Services
from stenivo.storage.errors import NotFoundError
from stenivo.transcription.fake import FakeTranscriber
from tests.audio_fakes import FakeBackend, standard_devices
from tests.integration.test_meeting_end import FakeNotifier, quiet

START = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
ONE = timedelta(minutes=1)
SECRET_TITLE = "Acquisition of Zephyr Corp"
ADA = RawAttendee(name="Ada Park", email="ada@example.com")
ME = RawAttendee(is_me=True, email="me@example.com")


def meeting_event(
    id: str = "sync@1",
    start: datetime = START,
    *,
    title: str = SECRET_TITLE,
    attendees: list[RawAttendee] | None = None,
    **kw: Any,
) -> RawEvent:
    people = [ADA, ME] if attendees is None else attendees
    kw.setdefault("location", "https://acme.zoom.us/j/1?pwd=x")
    return RawEvent(
        id=id,
        calendar_id="work",
        title=title,
        start=start,
        end=start + timedelta(minutes=30),
        organizer=people[0] if people else None,
        attendees=people,
        notes="Private agenda",
        **kw,
    )


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def notifier() -> FakeNotifier:
    return FakeNotifier()


class Starting(FakeNotifier):
    def __init__(self) -> None:
        super().__init__()
        self.starting = 0

    def meeting_starting(self) -> None:
        self.starting += 1


@pytest.fixture
def starting() -> Starting:
    return Starting()


@pytest.fixture
async def svc(settings: Settings, starting: Starting) -> AsyncIterator[Services]:
    services = await Services.start(
        settings,
        MemorySecretStore(),
        overrides=Overrides(
            source_factory=quiet,
            transcriber_factory=lambda _user: FakeTranscriber(),
            llm_factory=lambda _user: DemoLLMProvider(),
            audio_backend=FakeBackend(devices=standard_devices(), default_index=0),
            notifier=starting,
        ),
    )
    await services.settings.update({"calendar_enabled": True})
    yield services
    await services.stop()


Make = Callable[..., ReminderService]


@pytest.fixture
def clock() -> Clock:
    return Clock(START - ONE)


@pytest.fixture
def make(svc: Services, starting: Starting, clock: Clock) -> Make:
    def build(*events: RawEvent, fail: bool = False) -> ReminderService:
        source = FakeCalendarSource(list(events), status="granted", fail=fail)
        calendar = CalendarService(source, svc.settings, clock=clock, zone=lambda: UTC)
        return ReminderService(
            calendar=calendar,
            settings=svc.settings,
            meetings=svc.meetings,
            sessions=svc.sessions,
            notifier=starting,
            clock=clock,
        )

    return build


async def test_asks_once_at_the_lead_time(make: Make, clock: Clock, starting: Starting) -> None:
    reminders = make(meeting_event())
    clock.now = START - 2 * ONE
    assert await reminders.check() == []
    assert starting.starting == 0

    clock.now = START - ONE
    [reminder] = await reminders.check()
    assert reminder.id == "sync@1"
    assert reminder.join_url == "https://acme.zoom.us/j/1?pwd=x"
    assert starting.starting == 1
    assert [r.id for r in reminders.active()] == ["sync@1"]

    clock.now = START
    await reminders.check()
    assert starting.starting == 1  # asked once
    assert [r.id for r in reminders.active()] == ["sync@1"]


async def test_the_banner_closes_ten_minutes_after_the_start(make: Make, clock: Clock) -> None:
    reminders = make(meeting_event())
    await reminders.check()
    clock.now = START + 10 * ONE
    assert reminders.active() == []  # without another calendar read


async def test_dismissed_is_not_asked_again_today(
    make: Make, clock: Clock, starting: Starting
) -> None:
    reminders = make(meeting_event())
    await reminders.check()
    reminders.dismiss("sync@1")
    assert reminders.active() == []
    clock.now = START + ONE
    assert await reminders.check() == []
    assert starting.starting == 1


async def test_a_restart_forgets(make: Make, starting: Starting) -> None:
    await make(meeting_event()).check()
    await make(meeting_event()).check()
    assert starting.starting == 2  # memory only (D56)


async def test_off_and_errors_ask_nothing(
    make: Make, svc: Services, clock: Clock, starting: Starting
) -> None:
    await svc.settings.update({"start_reminders": False})
    assert await make(meeting_event()).check() == []
    await svc.settings.update({"start_reminders": True, "calendar_enabled": False})
    assert await make(meeting_event()).check() == []
    await svc.settings.update({"calendar_enabled": True})
    failing = make(meeting_event(), fail=True)
    assert await failing.check() == []
    assert starting.starting == 0


async def test_a_failed_read_is_retried_next_minute(make: Make, clock: Clock) -> None:
    reminders = make(meeting_event(), fail=True)
    assert await reminders.check() == []
    reminders._calendar._source.fail = False  # type: ignore[attr-defined]
    clock.now = START
    assert [r.id for r in await reminders.check()] == ["sync@1"]


async def test_solo_declined_and_all_day_events_are_skipped(make: Make) -> None:
    reminders = make(
        meeting_event("focus", attendees=[ME], location=None),
        meeting_event("declined", declined=True),
        meeting_event("holiday", all_day=True),
    )
    # A solo block whose location is a plain room has no link and nobody else.
    assert await reminders.check() == []


async def test_lead_time_setting(make: Make, svc: Services, clock: Clock) -> None:
    await svc.settings.update({"reminder_lead_minutes": 5})
    reminders = make(meeting_event())
    clock.now = START - 5 * ONE
    assert [r.id for r in await reminders.check()] == ["sync@1"]
    with pytest.raises(ValueError, match="reminder_lead_minutes"):
        await svc.settings.update({"reminder_lead_minutes": 3})


async def test_record_makes_the_meeting_from_the_event_and_starts_it(
    make: Make, svc: Services, clock: Clock
) -> None:
    reminders = make(meeting_event())
    await reminders.check()
    result = await reminders.record("sync@1", join=True)
    try:
        assert result.error is None
        assert result.join_url == "https://acme.zoom.us/j/1?pwd=x"
        detail = await svc.meetings.get(result.meeting_id)
        assert detail.title == SECRET_TITLE
        assert detail.status == MeetingStatus.RECORDING
        assert [(p.display_name, p.email) for p in detail.participants] == [
            ("Ada Park", "ada@example.com"),
            ("Me", None),  # the user has no email in the list (M19)
        ]
        assert detail.calendar_event_id == "sync@1"
        assert detail.scheduled_start == START
        assert detail.join_url == "https://acme.zoom.us/j/1?pwd=x"
        assert detail.manual_notes == ""  # nothing from the event notes
        assert reminders.active() == []
        clock.now = START + ONE
        assert await reminders.check() == []  # recording now
    finally:
        await svc.sessions.stop(result.meeting_id)


async def test_record_without_join_gives_no_link(make: Make, svc: Services) -> None:
    reminders = make(meeting_event())
    await reminders.check()
    result = await reminders.record("sync@1", join=False)
    assert result.join_url is None
    await svc.sessions.stop(result.meeting_id)


async def test_nothing_is_asked_while_another_meeting_records(
    make: Make, svc: Services, starting: Starting
) -> None:
    other = await svc.meetings.create(MeetingCreate(title="Other"), default_template_id="general")
    await svc.sessions.start(other.id, StartRequest())
    try:
        reminders = make(meeting_event())
        assert await reminders.check() == []
        assert reminders.active() == []
        assert starting.starting == 0
    finally:
        await svc.sessions.stop(other.id)


async def test_a_saved_draft_is_the_meeting_that_starts(make: Make, svc: Services) -> None:
    link = CalendarLink(event_id="sync@1", start=START, end=START + 30 * ONE)
    draft = await svc.meetings.create(
        MeetingCreate(title="Prepped", event=link), default_template_id="general"
    )
    reminders = make(meeting_event())
    [reminder] = await reminders.check()
    assert reminder.draft_id == draft.id
    result = await reminders.record("sync@1", join=False)
    assert result.meeting_id == draft.id
    assert (await svc.meetings.get(draft.id)).status == MeetingStatus.RECORDING
    page = await svc.meetings.list(MeetingQuery())
    assert page.total == 1
    await svc.sessions.stop(draft.id)


async def test_a_recorded_event_is_not_asked(make: Make, svc: Services, clock: Clock) -> None:
    reminders = make(meeting_event())
    await reminders.check()
    result = await reminders.record("sync@1", join=False)
    await svc.sessions.stop(result.meeting_id)
    fresh = make(meeting_event())  # even after a restart
    clock.now = START + ONE
    assert await fresh.check() == []


async def test_record_a_closed_reminder(make: Make, clock: Clock) -> None:
    reminders = make(meeting_event())
    await reminders.check()
    clock.now = START + 10 * ONE
    with pytest.raises(NotFoundError):
        await reminders.record("sync@1", join=False)
    with pytest.raises(NotFoundError):
        await reminders.record("unknown", join=False)


async def test_logs_carry_no_event_content(
    make: Make, svc: Services, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    reminders = make(meeting_event())
    await reminders.check()
    result = await reminders.record("sync@1", join=True)
    await svc.sessions.stop(result.meeting_id)
    text = "\n".join(
        f"{r.getMessage()} {r.__dict__}" for r in caplog.records if r.name.startswith("stenivo")
    )
    for secret in (SECRET_TITLE, "Ada Park", "ada@example.com", "zoom.us", "Private agenda"):
        assert secret not in text


def test_checks_land_just_after_the_minute() -> None:
    at = datetime(2026, 12, 21, 14, 58, 30, tzinfo=UTC)
    assert _until_next_minute(at) == 31
    assert _until_next_minute(at.replace(second=0)) == 1
    assert _until_next_minute(at.replace(second=1)) == 60


def test_the_demo_has_a_meeting_starting_after_launch() -> None:
    launch = datetime(2026, 12, 21, 14, 58, 20, tzinfo=UTC)
    events = {e.id: e for e in demo_source(lambda: launch)._events()}  # type: ignore[operator]
    design = events["demo-design"]
    assert design.start == launch + ONE
    assert design.title == "Design review"


# --- API ---------------------------------------------------------------------


@pytest.fixture
async def api(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    soon = datetime.now(UTC) + timedelta(seconds=30)
    source = FakeCalendarSource([meeting_event(start=soon)], status="granted")
    app = create_app(
        settings,
        overrides=Overrides(
            secret_store=MemorySecretStore(),
            audio_backend=FakeBackend(devices=standard_devices(), default_index=0),
            source_factory=quiet,
            transcriber_factory=lambda _u: FakeTranscriber(),
            llm_factory=lambda _u: DemoLLMProvider(),
            notifier=Starting(),
            calendar_source=source,
        ),
    )
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as http,
    ):
        http.app = app  # type: ignore[attr-defined]
        yield http


async def test_reminders_api(api: httpx.AsyncClient, auth: dict[str, str]) -> None:
    assert (await api.get("/api/reminders")).status_code == 401
    assert (await api.get("/api/reminders", headers=auth)).json() == {"reminders": []}

    saved = await api.patch("/api/settings", headers=auth, json={"calendar_enabled": True})
    assert saved.status_code == 200
    services: Services = api.app.state.services  # type: ignore[attr-defined]
    await services.reminders.check()
    [listed] = (await api.get("/api/reminders", headers=auth)).json()["reminders"]
    assert listed["title"] == SECRET_TITLE
    assert listed["draft_id"] is None
    assert "notes" not in listed

    record = "/api/reminders/record"
    bad = await api.post(record, headers=auth, json={"id": "sync@1", "later": True})
    assert bad.status_code == 422
    assert (await api.post(record, headers=auth, json={"join": True})).status_code == 422
    long_id = {"id": "x" * 301}
    assert (await api.post("/api/reminders/dismiss", headers=auth, json=long_id)).status_code == 422
    assert (await api.post(record, headers=auth, json={"id": "nope"})).status_code == 404

    recorded = await api.post(record, headers=auth, json={"id": "sync@1", "join": True})
    assert recorded.status_code == 200, recorded.text
    body = recorded.json()
    assert body["join_url"] == "https://acme.zoom.us/j/1?pwd=x"
    assert body["error"] is None
    assert (await api.get("/api/reminders", headers=auth)).json() == {"reminders": []}
    stop = await api.post(f"/api/meetings/{body['meeting_id']}/session/stop", headers=auth)
    assert stop.status_code == 200


async def test_dismiss_api(api: httpx.AsyncClient, auth: dict[str, str]) -> None:
    await api.patch("/api/settings", headers=auth, json={"calendar_enabled": True})
    services: Services = api.app.state.services  # type: ignore[attr-defined]
    await services.reminders.check()
    gone = await api.post("/api/reminders/dismiss", headers=auth, json={"id": "sync@1"})
    assert gone.status_code == 204
    assert (await api.get("/api/reminders", headers=auth)).json() == {"reminders": []}


async def test_saving_reminder_settings_checks_at_once(
    api: httpx.AsyncClient, auth: dict[str, str]
) -> None:
    services: Services = api.app.state.services  # type: ignore[attr-defined]
    kicked: list[bool] = []
    services.reminders.kick = lambda: kicked.append(True)  # type: ignore[method-assign]
    await api.patch("/api/settings", headers=auth, json={"theme": "dark"})
    assert kicked == []
    await api.patch("/api/settings", headers=auth, json={"start_reminders": False})
    await api.post("/api/calendar/access", headers=auth)
    assert kicked == [True, True]


async def test_the_loop_runs_a_check_when_kicked(make: Make, clock: Clock) -> None:
    import asyncio

    reminders = make(meeting_event())
    checks: list[int] = []
    real = reminders.check

    async def counted() -> list[Any]:
        checks.append(1)
        return await real()

    reminders.check = counted  # type: ignore[method-assign]
    loop = asyncio.create_task(reminders.run_forever())
    try:
        for _ in range(50):
            if checks:
                break
            await asyncio.sleep(0.01)
        reminders.kick()
        for _ in range(50):
            if len(checks) >= 2:
                break
            await asyncio.sleep(0.01)
        assert len(checks) >= 2
    finally:
        loop.cancel()
