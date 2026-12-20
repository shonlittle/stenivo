"""The calendar source seam: EventKit in the app, a fake in tests and the demo."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from stenivo.domain.calendar import AccessStatus, CalendarInfo, RawEvent


class CalendarError(Exception):
    """The calendar could not be read (the message carries no event content)."""


class CalendarSource(Protocol):
    def status(self) -> AccessStatus:
        """Whether this app may read the calendar; never asks."""
        ...

    async def request_access(self) -> AccessStatus:
        """Ask macOS once (it shows its own prompt); returns the new status."""
        ...

    async def calendars(self) -> list[CalendarInfo]: ...

    async def events(
        self, start: datetime, end: datetime, calendar_ids: Sequence[str] | None
    ) -> list[RawEvent]:
        """Event occurrences overlapping [start, end) in the given calendars (None = all)."""
        ...
