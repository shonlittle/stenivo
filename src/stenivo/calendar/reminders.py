"""Start reminders from the calendar (M20, D54-D56).

Once a minute (on the minute, when events start) the calendar is read for
events under way or starting within the lead time; ``domain.reminders.due``
picks the ones to ask about. A new one gets a notification without content
and the window to the front (D55); the app shows the banner from
``active()``. Nothing records without the user's click: ``record`` makes the
meeting from the event (or starts the draft saved for it) through the same
paths as New meeting. What was asked or dismissed is kept in memory for the
day only (D56). Logs carry counts and timings, never event content.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

from stenivo.calendar.service import CalendarService
from stenivo.domain.calendar import CalendarLink
from stenivo.domain.meeting import MeetingCreate, ParticipantIn
from stenivo.domain.reminders import OPEN_FOR, RecordResult, Reminder, due
from stenivo.domain.session import StartRequest
from stenivo.session.controller import SessionController, SessionError
from stenivo.session.notify import Notifier
from stenivo.storage.errors import NotFoundError
from stenivo.storage.meetings import MeetingRepository
from stenivo.storage.settings_store import SettingsStore

logger = logging.getLogger(__name__)

CLOSED = "This reminder has closed."


class ReminderService:
    def __init__(
        self,
        *,
        calendar: CalendarService,
        settings: SettingsStore,
        meetings: MeetingRepository,
        sessions: SessionController,
        notifier: Notifier,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._calendar = calendar
        self._settings = settings
        self._meetings = meetings
        self._sessions = sessions
        self._notifier = notifier
        self._clock = clock
        self._open: list[Reminder] = []
        self._asked: dict[str, date] = {}  # notified once per occurrence
        self._done: dict[str, date] = {}  # dismissed or answered
        self._lock = asyncio.Lock()
        self._wake = asyncio.Event()

    # ---------------------------------------------------------------- loop

    async def run_forever(self) -> None:
        while True:
            self._wake.clear()
            try:
                await self.check()
            except Exception as exc:  # never let one bad read end the loop
                logger.warning("Reminder check failed: %s", type(exc).__name__)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), _until_next_minute(datetime.now(UTC)))

    def kick(self) -> None:
        """Check now: the calendar or reminder settings, or calendar access, changed."""
        self._wake.set()

    async def check(self) -> list[Reminder]:
        """Read the calendar once, refresh the open reminders, notify new ones."""
        async with self._lock:
            now = self._clock()
            self._forget_other_days(now.date())
            values = (await self._settings.get()).values
            if not (values.calendar_enabled and values.start_reminders):
                self._open = []
                return []
            lead = timedelta(minutes=values.reminder_lead_minutes)
            started = time.monotonic()
            # A minute of margin so an event starting at the next tick is read too.
            events = await self._calendar.soon(lead + timedelta(minutes=1))
            if events is None:
                self._open = []
                return []
            linked = await self._meetings.for_events([e.id for e in events])
            self._open = due(
                events,
                now,
                lead=lead,
                recording=self._sessions.active_meeting_id is not None,
                linked=linked,
                skip=self._done.keys(),
            )
            new = [r for r in self._open if r.id not in self._asked]
            for reminder in new:
                self._asked[reminder.id] = now.date()
            if new:
                self._notifier.meeting_starting()
            logger.info(
                "Reminders checked",
                extra={
                    "events_read": len(events),
                    "reminders_open": len(self._open),
                    "reminders_new": len(new),
                    "ms": round((time.monotonic() - started) * 1000),
                },
            )
            return list(self._open)

    # ----------------------------------------------------------------- API

    def active(self) -> list[Reminder]:
        """Open reminders as of now: closes them on time between checks."""
        if self._sessions.active_meeting_id is not None:
            return []
        now = self._clock()
        return [
            r
            for r in self._open
            if r.id not in self._done and now < r.start + OPEN_FOR and now < r.end
        ]

    def dismiss(self, reminder_id: str) -> None:
        """*Not this one*: never ask about this occurrence again today."""
        self._done[reminder_id] = self._clock().date()
        self._open = [r for r in self._open if r.id != reminder_id]

    async def record(self, reminder_id: str, *, join: bool) -> RecordResult:
        """*Record* / *Join and record*: make the meeting from the event (or use
        the draft saved for it) and start it, as New meeting does."""
        reminder = next((r for r in self.active() if r.id == reminder_id), None)
        if reminder is None:
            raise NotFoundError(CLOSED)
        self.dismiss(reminder_id)
        meeting_id = reminder.draft_id or await self._create(reminder)
        error = None
        try:
            await self._sessions.start(meeting_id, StartRequest())
        except SessionError as exc:
            # The meeting exists as a draft; the live page shows why (like New meeting).
            error = str(exc)
        logger.info(
            "Reminder answered",
            extra={"meeting_id": meeting_id, "join": join, "started": error is None},
        )
        return RecordResult(
            meeting_id=meeting_id,
            join_url=reminder.join_url if join else None,
            error=error,
        )

    # ------------------------------------------------------------- helpers

    async def _create(self, reminder: Reminder) -> str:
        default_template = (await self._settings.get()).values.default_template_id
        detail = await self._meetings.create(
            MeetingCreate(
                title=reminder.title,
                participants=[
                    ParticipantIn(display_name=a.name, email=a.email) for a in reminder.attendees
                ],
                event=CalendarLink(
                    event_id=reminder.id,
                    start=reminder.start,
                    end=reminder.end,
                    join_url=reminder.join_url,
                ),
            ),
            default_template_id=default_template,
        )
        return detail.id

    def _forget_other_days(self, today: date) -> None:
        self._asked = {k: d for k, d in self._asked.items() if d == today}
        self._done = {k: d for k, d in self._done.items() if d == today}


def _until_next_minute(now: datetime) -> float:
    """Seconds to one second past the next minute, so a check lands as events start."""
    nxt = now.replace(second=1, microsecond=0)
    if nxt <= now:
        nxt += timedelta(minutes=1)
    return (nxt - now).total_seconds()
