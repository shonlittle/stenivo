from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from stenivo.domain.calendar import (
    ME,
    UNTITLED,
    CalendarInfo,
    RawAttendee,
    RawEvent,
    attendees,
    is_video_link,
    selected,
    upcoming,
    video_link,
    window_end,
)

LA = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 12, 19, 9, 0, tzinfo=LA)  # Saturday 09:00 local


def event(start: datetime, minutes: int = 30, **kw: object) -> RawEvent:
    data: dict[str, object] = {
        "id": f"e{start.isoformat()}",
        "calendar_id": "work",
        "title": "Sync",
        "start": start,
        "end": start + timedelta(minutes=minutes),
    }
    data.update(kw)
    return RawEvent.model_validate(data)


def test_window_ends_at_local_midnight_after_tomorrow() -> None:
    assert window_end(NOW) == datetime(2026, 12, 21, 0, 0, tzinfo=LA)
    # Late in the evening in LA is already the next day in UTC: local time decides.
    late = datetime(2026, 12, 19, 23, 30, tzinfo=LA)
    assert window_end(late.astimezone(UTC), LA) == datetime(2026, 12, 21, 0, 0, tzinfo=LA)


def test_window_crosses_a_dst_change_on_local_midnight() -> None:
    before_change = datetime(2026, 3, 7, 12, 0, tzinfo=LA)  # DST starts 8 March
    assert window_end(before_change.astimezone(UTC), LA) == datetime(2026, 3, 9, tzinfo=LA)


def test_picks_events_under_way_today_and_tomorrow_in_order() -> None:
    events = [
        event(NOW + timedelta(days=1, hours=1), title="Tomorrow"),
        event(NOW + timedelta(hours=2), title="Later today"),
        event(NOW - timedelta(minutes=10), title="Under way"),
        event(NOW - timedelta(hours=2), title="Over"),  # ended 08:30
        event(NOW + timedelta(days=1, hours=14, minutes=59), title="23:59 tomorrow"),
        event(datetime(2026, 12, 21, 0, 0, tzinfo=LA), title="Day after"),
    ]
    picked = upcoming(events, NOW, LA)
    assert [(e.title, e.day) for e in picked] == [
        ("Under way", "now"),
        ("Later today", "today"),
        ("Tomorrow", "tomorrow"),
        ("23:59 tomorrow", "tomorrow"),
    ]


def test_leaves_out_all_day_declined_cancelled_and_broken_events() -> None:
    soon = NOW + timedelta(hours=1)
    events = [
        event(soon, title="All day", all_day=True),
        event(soon, title="Declined", declined=True),
        event(soon, title="Cancelled", cancelled=True),
        event(soon, minutes=0, title="Zero length"),
        event(soon, title="Kept"),
    ]
    assert [e.title for e in upcoming(events, NOW, LA)] == ["Kept"]


def test_ending_exactly_now_is_over() -> None:
    assert upcoming([event(NOW - timedelta(minutes=30))], NOW, LA) == []


def test_untitled_and_long_titles() -> None:
    picked = upcoming(
        [event(NOW, title=None), event(NOW + timedelta(hours=1), title="  a\n b " + "x" * 300)],
        NOW,
        LA,
    )
    assert picked[0].title == UNTITLED
    assert picked[1].title.startswith("a b x")
    assert len(picked[1].title) == 200


def test_attendees_once_with_me_last_and_emails() -> None:
    organizer = RawAttendee(name="Ada Park", email="mailto:Ada@Example.com")
    raw = event(
        NOW,
        organizer=organizer,
        attendees=[
            RawAttendee(name="Ada P.", email="ada@example.com"),  # same email as organiser
            RawAttendee(is_me=True, email="me@example.com", name="Shown Name"),
            RawAttendee(name="Ravi Shah"),
            RawAttendee(name="ravi  shah"),  # same name, no email
            RawAttendee(email="lee@example.com"),  # no name: from the email
            RawAttendee(name="", email="not-an-email"),  # nothing usable
            RawAttendee(is_me=True),
        ],
    )
    people = attendees(raw)
    assert [(p.name, p.email, p.me) for p in people] == [
        ("Ada Park", "ada@example.com", False),
        ("Ravi Shah", None, False),
        ("lee", "lee@example.com", False),
        (ME, None, True),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "https://zoom.us/j/123456789?pwd=abc",
        "https://acme.zoom.us/j/123",
        "https://meet.google.com/abc-defg-hij",
        "https://teams.microsoft.com/l/meetup-join/19%3ameeting/0?context=x",
        "https://teams.live.com/meet/9876",
        "https://acme.webex.com/acme/j.php?MTID=m1",
    ],
)
def test_each_provider(text: str) -> None:
    assert video_link(text) == text
    assert is_video_link(text)


def test_link_buried_in_notes_is_the_only_thing_taken() -> None:
    notes = (
        "Agenda: pricing.\nDial-in +1 555 0100, code 0100#\n"
        "Join: <https://acme.zoom.us/j/555?pwd=x>.\nMore: https://meet.google.com/zzz"
    )
    assert video_link(None, "Room 4", notes) == "https://acme.zoom.us/j/555?pwd=x"


def test_url_and_location_come_before_notes() -> None:
    assert (
        video_link("https://meet.google.com/a", "https://zoom.us/j/1", "https://zoom.us/j/2")
        == "https://meet.google.com/a"
    )
    assert video_link(None, "https://zoom.us/j/1", "https://zoom.us/j/2") == "https://zoom.us/j/1"


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "Room 4",
        "http://zoom.us/j/1",  # not https
        "https://example.com/zoom.us/j/1",
        "https://zoom.us.evil.com/j/1",
        "https://notzoom.us/j/1",
        "https://docs.google.com/document/d/1",
    ],
)
def test_no_video_link(text: str | None) -> None:
    assert video_link(text) is None


def test_is_video_link_needs_the_whole_value() -> None:
    assert not is_video_link("Join https://zoom.us/j/1")
    assert not is_video_link("http://zoom.us/j/1")


def test_selected_calendars() -> None:
    cals = [CalendarInfo(id="a", title="A"), CalendarInfo(id="b", title="B")]
    assert selected(cals, []) is None
    assert selected(cals, ["b", "gone"]) == ["b"]
    assert selected(cals, ["gone"]) is None  # every choice removed: read them all


def test_event_needs_aware_times() -> None:
    with pytest.raises(ValueError, match="timezone"):
        RawEvent(id="x", calendar_id="c", title="t", start=datetime(2026, 1, 1), end=NOW)


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("Park, Ada", "Ada Park"),
        ("Park,Ada", "Ada Park"),
        ("Ada Park, PhD", "Ada Park PhD"),
        ("Ada Park, Jr.", "Ada Park Jr."),
        ("Park, Ada, Dr", "Park Ada Dr"),
        (",", ""),
    ],
)
def test_names_never_carry_commas(raw: str, shown: str) -> None:
    people = attendees(event(NOW, attendees=[RawAttendee(name=raw, email="x@example.com")]))
    assert people[0].name == (shown or "x")
