"""Start reminders from the calendar (M20, D54): which events to ask about now.

Pure: given the events M19 offers, the time, the lead the user chose, whether
something is recording and which meetings already belong to an event, pick
the events to ask "Record this meeting?" about. Only events that look like
meetings count (another attendee or a video link), so focus blocks and notes
to yourself never ask.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from datetime import datetime, timedelta

from pydantic import AwareDatetime, BaseModel, ConfigDict

from stenivo.domain.calendar import Attendee, EventId, UpcomingEvent
from stenivo.domain.enums import MeetingStatus

# A reminder stays open until this long after the event starts (D55).
OPEN_FOR = timedelta(minutes=10)


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Reminder(_Model):
    """One open "Record this meeting?" question, keyed by the event occurrence."""

    id: str
    calendar_id: str
    title: str
    start: AwareDatetime
    end: AwareDatetime
    attendees: list[Attendee]
    join_url: str | None
    draft_id: str | None = None  # a meeting saved for later from this event (M16)


class ReminderList(_Model):
    reminders: list[Reminder]


class DismissRequest(_Model):
    id: EventId


class RecordRequest(_Model):
    id: EventId
    join: bool = False  # also open the video link


class RecordResult(_Model):
    meeting_id: str
    join_url: str | None = None  # for the page to open (Join and record)
    error: str | None = None  # the meeting exists but didn't start (like New meeting)


def looks_like_meeting(event: UpcomingEvent) -> bool:
    return event.join_url is not None or any(not a.me for a in event.attendees)


def due(
    events: Iterable[UpcomingEvent],
    now: datetime,
    *,
    lead: timedelta,
    recording: bool,
    linked: Mapping[str, tuple[str, MeetingStatus]],
    skip: Collection[str] = (),
) -> list[Reminder]:
    """Events to ask about at ``now``, soonest first.

    ``linked`` maps an event occurrence id to its newest meeting (id, status):
    a draft is offered to start, any other status means the event was already
    recorded. ``skip`` holds occurrences the user dismissed or answered.
    """
    if recording:
        return []
    picked: list[Reminder] = []
    for event in events:
        if event.id in skip or not looks_like_meeting(event):
            continue
        if not (event.start - lead <= now < event.start + OPEN_FOR) or now >= event.end:
            continue
        draft_id = None
        if event.id in linked:
            meeting_id, status = linked[event.id]
            if status != MeetingStatus.DRAFT:
                continue
            draft_id = meeting_id
        picked.append(
            Reminder(
                id=event.id,
                calendar_id=event.calendar_id,
                title=event.title,
                start=event.start,
                end=event.end,
                attendees=event.attendees,
                join_url=event.join_url,
                draft_id=draft_id,
            )
        )
    return sorted(picked, key=lambda r: (r.start, r.title))
