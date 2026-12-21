"""A calendar without macOS: scripted events for tests, demo events for the demo."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta

from stenivo.calendar.base import CalendarError
from stenivo.domain.calendar import AccessStatus, CalendarInfo, RawAttendee, RawEvent

DEMO_CALENDARS = [
    CalendarInfo(id="work", title="Work", color="#3b82f6", account="Demo"),
    CalendarInfo(id="home", title="Home", color="#22c55e", account="Demo"),
]


class FakeCalendarSource:
    def __init__(
        self,
        events: Sequence[RawEvent] | Callable[[], Sequence[RawEvent]] = (),
        *,
        calendars: Sequence[CalendarInfo] = DEMO_CALENDARS,
        status: AccessStatus = "not_asked",
        answer: AccessStatus = "granted",
        fail: bool = False,
    ) -> None:
        self._events = events
        self._calendars = list(calendars)
        self._status: AccessStatus = status
        self._answer: AccessStatus = answer
        self.fail = fail
        self.asked = 0
        self.reads: list[tuple[datetime, datetime, list[str] | None]] = []

    def status(self) -> AccessStatus:
        return self._status

    async def request_access(self) -> AccessStatus:
        self.asked += 1
        if self._status == "not_asked":
            self._status = self._answer
        return self._status

    async def calendars(self) -> list[CalendarInfo]:
        return list(self._calendars)

    async def events(
        self, start: datetime, end: datetime, calendar_ids: Sequence[str] | None
    ) -> list[RawEvent]:
        if self.fail:
            raise CalendarError("scripted failure")
        ids = list(calendar_ids) if calendar_ids is not None else None
        self.reads.append((start, end, ids))
        events = self._events() if callable(self._events) else self._events
        return [
            e
            for e in events
            if e.end > start and e.start < end and (ids is None or e.calendar_id in ids)
        ]


def demo_events(
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    *,
    starting_at: datetime | None = None,
) -> list[RawEvent]:
    """One meeting under way and one tomorrow morning, plus two the list leaves
    out; with ``starting_at``, also one that starts then (for start reminders)."""
    current = now().replace(second=0, microsecond=0)
    local = current.astimezone()
    tomorrow = (local + timedelta(days=1)).replace(hour=10, minute=0)
    team = [
        RawAttendee(name="Ada Park", email="ada@example.com"),
        RawAttendee(name="Ravi Shah", email="ravi@example.com"),
        RawAttendee(is_me=True, email="me@example.com"),
    ]
    events = [
        RawEvent(
            id="demo-sync",
            calendar_id="work",
            title="Team weekly sync",
            start=current - timedelta(minutes=10),
            end=current + timedelta(minutes=20),
            organizer=team[0],
            attendees=team,
            location="https://zoom.us/j/5550100?pwd=demo",
            notes="Agenda: launch checklist. Dial-in: +1 555 0100, code 0100",
        ),
        RawEvent(
            id="demo-pricing",
            calendar_id="work",
            title="Pricing review",
            start=tomorrow,
            end=tomorrow + timedelta(minutes=45),
            organizer=RawAttendee(name="Mina Okafor", email="mina@example.com"),
            attendees=[RawAttendee(name="Mina Okafor", email="mina@example.com"), team[2]],
            notes="Join: https://meet.google.com/abc-defg-hij",
        ),
        RawEvent(
            id="demo-holiday",
            calendar_id="home",
            title="Office closed",
            start=local.replace(hour=0, minute=0),
            end=local.replace(hour=0, minute=0) + timedelta(days=1),
            all_day=True,
        ),
        RawEvent(
            id="demo-declined",
            calendar_id="work",
            title="Optional lunch talk",
            start=current + timedelta(hours=2),
            end=current + timedelta(hours=3),
            declined=True,
        ),
    ]
    if starting_at is not None:
        events.append(
            RawEvent(
                id="demo-design",
                calendar_id="work",
                title="Design review",
                start=starting_at,
                end=starting_at + timedelta(minutes=30),
                organizer=team[1],
                attendees=[team[1], team[2]],
                url="https://example.webex.com/meet/design",
            )
        )
    return events


def demo_source(now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> FakeCalendarSource:
    """The demo calendar; "Design review" starts a minute after launch, so the
    start reminder shows straight away (its lead time is a minute by default)."""
    starting_at = now() + timedelta(minutes=1)
    return FakeCalendarSource(lambda: demo_events(now, starting_at=starting_at))
