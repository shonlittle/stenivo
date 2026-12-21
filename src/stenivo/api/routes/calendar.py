"""Upcoming meetings from the Mac's Calendar (M19): access, calendars and events."""

from __future__ import annotations

from fastapi import APIRouter

from stenivo.api.deps import ServicesDep
from stenivo.domain.calendar import CalendarState, UpcomingList

router = APIRouter(prefix="/api/calendar", tags=["calendar"])


@router.get("")
async def get_calendar(services: ServicesDep) -> CalendarState:
    """Whether it's on, whether macOS allows access, and the calendars to choose from."""
    return await services.calendar.state()


@router.post("/access")
async def request_access(services: ServicesDep) -> CalendarState:
    """Ask macOS for calendar access (its prompt appears once; later calls just report)."""
    state = await services.calendar.request_access()
    services.reminders.kick()  # access may have just been granted (M20)
    return state


@router.get("/upcoming")
async def get_upcoming(services: ServicesDep) -> UpcomingList:
    """Events from now to the end of tomorrow; empty, with the reason, when off or denied."""
    return await services.calendar.upcoming()
