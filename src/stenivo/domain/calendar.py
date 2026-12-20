"""Upcoming meetings from the Mac's calendar (M19, D51): which events to offer.

Pure: a calendar source hands over raw events; this module keeps the ones a
meeting could be made from (timed, not declined or cancelled, from now to the
end of tomorrow), shapes their attendees and finds the video link. Event notes
are only searched for that link and never leave this module.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from datetime import datetime, time, timedelta, tzinfo
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints

ME = "Me"
MAX_TITLE = 200
MAX_NAME = 120
MAX_EMAIL = 200
MAX_URL = 2000
MAX_ATTENDEES = 100
UNTITLED = "Untitled event"

AccessStatus = Literal["not_asked", "granted", "denied", "restricted", "unavailable"]
# Why the Upcoming list is empty when it isn't just a free day.
EmptyReason = Literal["off", "not_asked", "denied", "restricted", "unavailable", "error"]
Day = Literal["now", "today", "tomorrow"]

EventId = Annotated[str, StringConstraints(min_length=1, max_length=300)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- What a source hands over ------------------------------------------------


class RawAttendee(_Model):
    name: str | None = None
    email: str | None = None
    is_me: bool = False
    declined: bool = False


class RawEvent(_Model):
    """One event occurrence as a calendar source reads it (never stored as is)."""

    id: str  # unique per occurrence
    calendar_id: str
    title: str | None
    start: AwareDatetime
    end: AwareDatetime
    all_day: bool = False
    cancelled: bool = False
    declined: bool = False  # the user's own answer
    organizer: RawAttendee | None = None
    attendees: list[RawAttendee] = []
    url: str | None = None
    location: str | None = None
    notes: str | None = None


class CalendarInfo(_Model):
    id: str
    title: str
    color: str | None = None  # "#rrggbb"
    account: str | None = None


# --- What the app shows and keeps --------------------------------------------


class Attendee(_Model):
    name: str
    email: str | None = None
    me: bool = False


class UpcomingEvent(_Model):
    id: str
    calendar_id: str
    title: str
    start: AwareDatetime
    end: AwareDatetime
    day: Day
    attendees: list[Attendee]
    join_url: str | None


class UpcomingList(_Model):
    events: list[UpcomingEvent]
    reason: EmptyReason | None = None  # set when the calendar wasn't read


class CalendarState(_Model):
    enabled: bool
    status: AccessStatus
    calendars: list[CalendarInfo]  # empty unless access is granted
    selected_ids: list[str]  # empty = all


class CalendarLink(_Model):
    """The event a new meeting was made from: kept on the meeting (D51)."""

    event_id: EventId
    start: AwareDatetime
    end: AwareDatetime
    join_url: Annotated[str, StringConstraints(max_length=MAX_URL)] | None = None


# --- Selection ---------------------------------------------------------------


def window_end(now: datetime, tz: tzinfo | None = None) -> datetime:
    """Local midnight at the end of tomorrow."""
    zone = tz or now.tzinfo
    local = now.astimezone(zone)
    return datetime.combine(local.date() + timedelta(days=2), time(0), tzinfo=zone)


def upcoming(
    events: Iterable[RawEvent], now: datetime, tz: tzinfo | None = None
) -> list[UpcomingEvent]:
    """Events a meeting could be made from: under way or starting before the end
    of tomorrow, timed, not cancelled or declined; sorted by start."""
    zone = tz or now.tzinfo
    end_of_window = window_end(now, zone)
    today = now.astimezone(zone).date()
    picked: list[UpcomingEvent] = []
    for event in events:
        if event.all_day or event.cancelled or event.declined:
            continue
        if event.end <= now or event.start >= end_of_window or event.end <= event.start:
            continue
        if event.start <= now:
            day: Day = "now"
        elif event.start.astimezone(zone).date() == today:
            day = "today"
        else:
            day = "tomorrow"
        picked.append(
            UpcomingEvent(
                id=event.id,
                calendar_id=event.calendar_id,
                title=_clip(event.title, MAX_TITLE) or UNTITLED,
                start=event.start,
                end=event.end,
                day=day,
                attendees=attendees(event),
                join_url=video_link(event.url, event.location, event.notes),
            )
        )
    picked.sort(key=lambda e: (e.start, e.end, e.title.casefold(), e.id))
    return picked


def attendees(event: RawEvent) -> list[Attendee]:
    """The organiser and the invited people, each once; the user's own entry is "Me"."""
    people: list[Attendee] = []
    seen: set[str] = set()
    raw = [event.organizer, *event.attendees] if event.organizer else list(event.attendees)
    for person in raw:
        if person.is_me:
            if "me" not in seen:
                seen.add("me")
                people.append(Attendee(name=ME, me=True))
            continue
        email = _email(person.email)
        name = _person_name(person.name) or (email.split("@")[0] if email else "")
        if not name:
            continue
        key = f"email:{email}" if email else f"name:{' '.join(name.casefold().split())}"
        if key in seen:
            continue
        seen.add(key)
        people.append(Attendee(name=name, email=email))
        if len(people) >= MAX_ATTENDEES:
            break
    # A meeting is "with" the others: the user goes last.
    people.sort(key=lambda a: a.me)
    return people


# --- Video links -------------------------------------------------------------

_URL = re.compile(r"https://[^\s<>\"'()\[\]{}]+", re.IGNORECASE)
_TRAILING = ".,;:!?*"


def _video_host(host: str) -> bool:
    host = host.lower().rstrip(".")

    def under(domain: str) -> bool:
        return host == domain or host.endswith("." + domain)

    return (
        under("zoom.us")
        or under("zoomgov.com")
        or host == "meet.google.com"
        or host in ("teams.microsoft.com", "teams.live.com")
        or under("webex.com")
    )


def video_link(*texts: str | None) -> str | None:
    """The first Zoom, Google Meet, Teams or Webex https link in the texts, or None.

    Only the link is returned: the rest of the text (agendas, dial-in codes)
    is never kept.
    """
    for text in texts:
        if not text:
            continue
        for match in _URL.finditer(text):
            url = match.group(0).rstrip(_TRAILING)
            if len(url) > MAX_URL:
                continue
            try:
                parts = urlsplit(url)
            except ValueError:
                continue
            if parts.scheme.lower() == "https" and parts.hostname and _video_host(parts.hostname):
                return url
    return None


def is_video_link(url: str) -> bool:
    return video_link(url) == url


# --- Helpers -----------------------------------------------------------------


def _clip(text: str | None, limit: int) -> str:
    return " ".join((text or "").split())[:limit].strip()


_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "phd", "md", "esq"}


def _person_name(value: str | None) -> str:
    """A display name without commas (the form lists people comma-separated).

    Directories often give "Park, Ada": that becomes "Ada Park". Other commas
    ("Ada Park, PhD") become spaces.
    """
    name = _clip(value, MAX_NAME)
    if "," not in name:
        return name
    parts = [p.strip() for p in name.split(",")]
    last, first = parts[0], parts[1] if len(parts) == 2 else ""
    if first and last and first.replace(".", "").casefold() not in _SUFFIXES:
        return _clip(f"{first} {last}", MAX_NAME)
    return _clip(" ".join(p for p in parts if p), MAX_NAME)


def _email(value: str | None) -> str | None:
    email = (value or "").strip()
    if email.lower().startswith("mailto:"):
        email = email[7:]
    email = email.strip().lower()
    if "@" not in email or len(email) > MAX_EMAIL or " " in email:
        return None
    return email


def selected(calendars: Sequence[CalendarInfo], ids: Sequence[str]) -> list[str] | None:
    """The calendars to read: the chosen ones that still exist, or None for all."""
    if not ids:
        return None
    known = {c.id for c in calendars}
    kept = [i for i in ids if i in known]
    return kept or None  # every chosen calendar is gone: read them all
