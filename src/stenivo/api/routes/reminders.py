"""Start reminders from the calendar (M20): the open questions and their answers.

The occurrence id travels in the body, not the path: calendar ids (Exchange's
especially) can contain "/" and "+".
"""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from stenivo.api.deps import ServicesDep
from stenivo.domain.reminders import DismissRequest, RecordRequest, RecordResult, ReminderList

router = APIRouter(prefix="/api/reminders", tags=["reminders"])


@router.get("")
async def list_reminders(services: ServicesDep) -> ReminderList:
    """Calendar meetings starting now that haven't been answered (empty when off)."""
    return ReminderList(reminders=services.reminders.active())


@router.post("/record")
async def record(services: ServicesDep, body: RecordRequest) -> RecordResult:
    """Make the meeting from the event (or start its saved draft) and start recording."""
    return await services.reminders.record(body.id, join=body.join)


@router.post("/dismiss", status_code=status.HTTP_204_NO_CONTENT)
async def dismiss(services: ServicesDep, body: DismissRequest) -> Response:
    """*Not this one*: don't ask about this event again today."""
    services.reminders.dismiss(body.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
