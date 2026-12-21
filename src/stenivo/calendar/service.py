"""Calendar state and the Upcoming list (M19): the source, filtered by the settings.

Read when New meeting opens and never copied into the database (D51); logs
carry counts and timings only.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from stenivo.calendar.base import CalendarError, CalendarSource
from stenivo.domain.calendar import (
    CalendarState,
    UpcomingEvent,
    UpcomingList,
    selected,
    upcoming,
    window_end,
)
from stenivo.storage.settings_store import SettingsStore

logger = logging.getLogger(__name__)


def local_zone() -> tzinfo:
    """This Mac's time zone, so "tomorrow" ends at local midnight across DST changes."""
    name = os.environ.get("TZ", "").lstrip(":")
    if not name:
        try:
            target = str(Path("/etc/localtime").resolve())
            name = target.split("zoneinfo/", 1)[1] if "zoneinfo/" in target else ""
        except OSError:
            name = ""
    if name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    fallback = datetime.now().astimezone().tzinfo
    return fallback or UTC


class CalendarService:
    def __init__(
        self,
        source: CalendarSource,
        settings: SettingsStore,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        zone: Callable[[], tzinfo] = local_zone,
    ) -> None:
        self._source = source
        self._settings = settings
        self._clock = clock
        self._zone = zone

    async def state(self) -> CalendarState:
        values = (await self._settings.get()).values
        status = self._source.status()
        calendars = []
        if status == "granted":
            try:
                calendars = await self._source.calendars()
            except CalendarError as exc:
                logger.warning("Calendar list failed", extra={"error": str(exc)})
        return CalendarState(
            enabled=values.calendar_enabled,
            status=status,
            calendars=calendars,
            selected_ids=list(values.calendar_ids),
        )

    async def request_access(self) -> CalendarState:
        await self._source.request_access()
        return await self.state()

    async def soon(self, within: timedelta) -> list[UpcomingEvent] | None:
        """Events under way or starting within ``within``, for start reminders
        (M20); ``None`` when the calendar is off, not allowed or failed."""
        values = (await self._settings.get()).values
        if not values.calendar_enabled or self._source.status() != "granted":
            return None
        now = self._clock()
        try:
            ids = None
            if values.calendar_ids:
                ids = selected(await self._source.calendars(), values.calendar_ids)
            raw = await self._source.events(now, now + within, ids)
        except CalendarError as exc:
            logger.warning("Calendar read failed", extra={"error": str(exc)})
            return None
        return upcoming(raw, now, self._zone())

    async def upcoming(self) -> UpcomingList:
        values = (await self._settings.get()).values
        if not values.calendar_enabled:
            return UpcomingList(events=[], reason="off")
        status = self._source.status()
        if status != "granted":
            return UpcomingList(events=[], reason=status)
        now = self._clock()
        zone = self._zone()
        started = time.monotonic()
        try:
            ids = None
            if values.calendar_ids:
                ids = selected(await self._source.calendars(), values.calendar_ids)
            raw = await self._source.events(now, window_end(now, zone), ids)
        except CalendarError as exc:
            logger.warning("Calendar read failed", extra={"error": str(exc)})
            return UpcomingList(events=[], reason="error")
        events = upcoming(raw, now, zone)
        logger.info(
            "Calendar read",
            extra={
                "events_read": len(raw),
                "events_offered": len(events),
                "ms": round((time.monotonic() - started) * 1000),
            },
        )
        return UpcomingList(events=events)
