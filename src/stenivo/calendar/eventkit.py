# pyright: basic
# PyObjC objects are untyped; this module keeps them from leaking out.
"""The Mac's own Calendar through EventKit, read-only (M19, D50).

Whatever accounts the user added to Calendar (iCloud, Google, Exchange) come
through here with no sign-in or network call of ours. macOS asks the user once
for access; until they allow it nothing is read. EventKit calls block, so they
run on one worker thread (an event store is used from a single thread).
Nothing read here is logged.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

from stenivo.calendar.base import CalendarError
from stenivo.domain.calendar import AccessStatus, CalendarInfo, RawAttendee, RawEvent

logger = logging.getLogger(__name__)

# EKAuthorizationStatus (macOS 14 renamed 3 to "full access" and added 4, write-only).
_STATUS: dict[int, AccessStatus] = {
    0: "not_asked",
    1: "restricted",
    2: "denied",
    3: "granted",
    4: "denied",  # write-only access can't read events
}
_EVENT_CANCELLED = 3  # EKEventStatusCanceled
_PARTICIPANT_DECLINED = 3  # EKParticipantStatusDeclined
_ACCESS_TIMEOUT_SECONDS = 300  # the user may leave the macOS prompt open a while


def _eventkit() -> Any | None:
    try:
        return importlib.import_module("EventKit")  # macOS only, optional
    except ImportError:
        return None


class EventKitCalendarSource:
    def __init__(self) -> None:
        self._ek: Any = _eventkit()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="eventkit")
        self._store: Any | None = None
        self._asking: Any | None = None

    # ---------------------------------------------------------------- status

    def status(self) -> AccessStatus:
        if self._ek is None:
            return "unavailable"
        code = int(
            self._ek.EKEventStore.authorizationStatusForEntityType_(self._ek.EKEntityTypeEvent)
        )
        return _STATUS.get(code, "denied")

    async def request_access(self) -> AccessStatus:
        if self._ek is None:
            return "unavailable"
        if self.status() != "not_asked":
            return self.status()
        loop = asyncio.get_running_loop()
        answered: asyncio.Future[bool] = loop.create_future()

        def done(granted: bool, error: Any) -> None:
            # Called on an EventKit thread.
            loop.call_soon_threadsafe(_settle, answered, bool(granted))

        def ask() -> None:
            # Kept on self: the store must outlive the prompt for the answer to arrive.
            store = self._ek.EKEventStore.alloc().init()
            self._asking = store
            if hasattr(store, "requestFullAccessToEventsWithCompletion_"):  # macOS 14+
                store.requestFullAccessToEventsWithCompletion_(done)
            else:
                store.requestAccessToEntityType_completion_(self._ek.EKEntityTypeEvent, done)

        await loop.run_in_executor(self._executor, ask)
        try:
            granted = await asyncio.wait_for(answered, _ACCESS_TIMEOUT_SECONDS)
        except TimeoutError:
            return self.status()
        # A store made before access was granted keeps seeing nothing.
        self._store = None
        self._asking = None
        logger.info("Calendar access answered", extra={"granted": granted})
        return self.status()

    # ------------------------------------------------------------------ reads

    async def calendars(self) -> list[CalendarInfo]:
        return await self._run(self._calendars)

    async def events(
        self, start: datetime, end: datetime, calendar_ids: Sequence[str] | None
    ) -> list[RawEvent]:
        ids = list(calendar_ids) if calendar_ids is not None else None
        return await self._run(lambda: self._events(start, end, ids))

    async def _run(self, work: Any) -> Any:
        if self._ek is None:
            raise CalendarError("EventKit is not available on this system")
        if self.status() != "granted":
            raise CalendarError("Calendar access has not been granted")
        loop = asyncio.get_running_loop()
        try:
            return await loop.run_in_executor(self._executor, work)
        except CalendarError:
            raise
        except Exception as exc:  # PyObjC raises assorted errors; keep content out
            raise CalendarError(f"Calendar read failed ({type(exc).__name__})") from None

    def _event_store(self) -> Any:
        if self._store is None:
            self._store = self._ek.EKEventStore.alloc().init()
        return self._store

    def _calendars(self) -> list[CalendarInfo]:
        store = self._event_store()
        found: list[CalendarInfo] = []
        for cal in store.calendarsForEntityType_(self._ek.EKEntityTypeEvent) or []:
            source = cal.source()
            found.append(
                CalendarInfo(
                    id=str(cal.calendarIdentifier()),
                    title=str(cal.title() or "Calendar"),
                    color=_hex(cal),
                    account=str(source.title()) if source is not None and source.title() else None,
                )
            )
        found.sort(key=lambda c: ((c.account or "").casefold(), c.title.casefold()))
        return found

    def _events(self, start: datetime, end: datetime, ids: list[str] | None) -> list[RawEvent]:
        nsdate: Any = importlib.import_module("Foundation").NSDate
        store = self._event_store()
        calendars = None
        if ids is not None:
            wanted = set(ids)
            calendars = [
                c
                for c in store.calendarsForEntityType_(self._ek.EKEntityTypeEvent) or []
                if str(c.calendarIdentifier()) in wanted
            ]
            if not calendars:
                return []
        predicate = store.predicateForEventsWithStartDate_endDate_calendars_(
            nsdate.dateWithTimeIntervalSince1970_(start.timestamp()),
            nsdate.dateWithTimeIntervalSince1970_(end.timestamp()),
            calendars,
        )
        events: list[RawEvent] = []
        for ev in store.eventsMatchingPredicate_(predicate) or []:
            raw = _event(ev)
            if raw is not None:
                events.append(raw)
        return events


def _settle(future: asyncio.Future[bool], value: bool) -> None:
    if not future.done():
        future.set_result(value)


def _date(value: Any) -> datetime:
    return datetime.fromtimestamp(float(value.timeIntervalSince1970()), UTC)


def _text(value: Any) -> str | None:
    return str(value) if value else None


def _person(participant: Any) -> RawAttendee:
    url = participant.URL()
    email = None
    if url is not None:
        spec = str(url.resourceSpecifier() or "")
        if str(url.scheme() or "").lower() == "mailto" or "@" in spec:
            email = spec
    return RawAttendee(
        name=_text(participant.name()),
        email=email,
        is_me=bool(participant.isCurrentUser()),
        declined=int(participant.participantStatus()) == _PARTICIPANT_DECLINED,
    )


def _event(ev: Any) -> RawEvent | None:
    start, end = ev.startDate(), ev.endDate()
    if start is None or end is None:
        return None
    begins = _date(start)
    attendees = [_person(p) for p in (ev.attendees() or [])]
    organizer = ev.organizer()
    identifier = _text(ev.eventIdentifier()) or _text(ev.calendarItemIdentifier()) or "event"
    calendar = ev.calendar()
    return RawEvent(
        # Occurrences of a repeating event share an identifier; the start tells them apart.
        id=f"{identifier}@{int(begins.timestamp())}",
        calendar_id=str(calendar.calendarIdentifier()) if calendar is not None else "",
        title=_text(ev.title()),
        start=begins,
        end=_date(end),
        all_day=bool(ev.isAllDay()),
        cancelled=int(ev.status()) == _EVENT_CANCELLED,
        declined=any(a.is_me and a.declined for a in attendees),
        organizer=_person(organizer) if organizer is not None else None,
        attendees=attendees,
        url=_text(ev.URL().absoluteString()) if ev.URL() is not None else None,
        location=_text(ev.location()),
        notes=_text(ev.notes()),
    )


def _hex(calendar: Any) -> str | None:
    try:
        space: Any = importlib.import_module("AppKit").NSColorSpace.sRGBColorSpace()
        color = calendar.color().colorUsingColorSpace_(space)
        r, g, b = (
            round(max(0.0, min(1.0, c)) * 255)
            for c in (color.redComponent(), color.greenComponent(), color.blueComponent())
        )
        return f"#{r:02x}{g:02x}{b:02x}"
    except Exception:  # colour is decoration only
        return None
