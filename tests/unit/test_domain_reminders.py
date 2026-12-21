"""Which calendar events get a "Record this meeting?" reminder (M20, D54)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from stenivo.domain.calendar import Attendee, UpcomingEvent
from stenivo.domain.enums import MeetingStatus
from stenivo.domain.reminders import OPEN_FOR, due, looks_like_meeting

T0 = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
ONE = timedelta(minutes=1)
OTHER = Attendee(name="Ada Park", email="ada@example.com")
ME = Attendee(name="Me", me=True)


def event(
    id: str = "e1",
    start: datetime = T0,
    minutes: int = 30,
    attendees: list[Attendee] | None = None,
    join_url: str | None = None,
    title: str = "Pricing review",
) -> UpcomingEvent:
    return UpcomingEvent(
        id=id,
        calendar_id="work",
        title=title,
        start=start,
        end=start + timedelta(minutes=minutes),
        day="today",
        attendees=[OTHER, ME] if attendees is None else attendees,
        join_url=join_url,
    )


def ids(now: datetime, *events: UpcomingEvent, lead: timedelta = ONE, **kw: object) -> list[str]:
    params: dict[str, object] = {"recording": False, "linked": {}} | kw
    return [r.id for r in due(events, now, lead=lead, **params)]  # type: ignore[arg-type]


def test_asks_from_the_lead_time_until_ten_minutes_after_the_start() -> None:
    e = event()
    assert ids(T0 - ONE - timedelta(seconds=1), e) == []
    assert ids(T0 - ONE, e) == ["e1"]
    assert ids(T0, e) == ["e1"]
    assert ids(T0 + OPEN_FOR - timedelta(seconds=1), e) == ["e1"]
    assert ids(T0 + OPEN_FOR, e) == []


def test_each_lead_time() -> None:
    e = event()
    assert ids(T0 - ONE, e, lead=timedelta(0)) == []
    assert ids(T0, e, lead=timedelta(0)) == ["e1"]
    assert ids(T0 - 5 * ONE, e, lead=5 * ONE) == ["e1"]
    assert ids(T0 - 2 * ONE, e, lead=2 * ONE) == ["e1"]


def test_a_short_event_that_has_ended_is_not_asked() -> None:
    e = event(minutes=5)
    assert ids(T0 + 5 * ONE, e) == []


def test_solo_blocks_are_skipped_but_a_video_link_counts() -> None:
    focus = event("focus", attendees=[ME])
    nobody = event("nobody", attendees=[])
    solo_call = event("call", attendees=[ME], join_url="https://zoom.us/j/1")
    assert not looks_like_meeting(focus)
    assert ids(T0, focus, nobody, solo_call) == ["call"]


def test_nothing_while_recording() -> None:
    assert ids(T0, event(), recording=True) == []


def test_a_recorded_event_is_not_asked_and_a_draft_is_offered() -> None:
    recorded = event("done")
    drafted = event("draft")
    linked = {
        "done": ("m1", MeetingStatus.COMPLETED),
        "draft": ("m2", MeetingStatus.DRAFT),
    }
    reminders = due([recorded, drafted], T0, lead=ONE, recording=False, linked=linked)
    assert [(r.id, r.draft_id) for r in reminders] == [("draft", "m2")]


def test_interrupted_or_live_meetings_count_as_recorded() -> None:
    for status in (MeetingStatus.INTERRUPTED, MeetingStatus.RECORDING, MeetingStatus.PAUSED):
        assert ids(T0, event(), linked={"e1": ("m", status)}) == []


def test_dismissed_events_are_skipped() -> None:
    assert ids(T0, event("a"), event("b"), skip={"a"}) == ["b"]


def test_soonest_first() -> None:
    later = event("later", start=T0 + ONE)
    sooner = event("sooner", start=T0 - ONE)
    assert ids(T0, later, sooner) == ["sooner", "later"]


def test_the_reminder_carries_what_the_banner_and_meeting_need() -> None:
    (r,) = due(
        [event(join_url="https://meet.google.com/abc-defg-hij")],
        T0,
        lead=ONE,
        recording=False,
        linked={},
    )
    assert r.title == "Pricing review"
    assert [a.name for a in r.attendees] == ["Ada Park", "Me"]
    assert r.join_url == "https://meet.google.com/abc-defg-hij"
    assert r.draft_id is None


def test_across_a_dst_change() -> None:
    # 2026-11-01 01:30 happens twice in New York; times stay aware, so the
    # second 01:30 (EST) is an hour after the first (EDT).
    ny = ZoneInfo("America/New_York")
    first = datetime(2026, 11, 1, 1, 30, tzinfo=ny, fold=0)
    second = datetime(2026, 11, 1, 1, 30, tzinfo=ny, fold=1)
    e = event(start=second.astimezone(UTC))
    assert ids(first.astimezone(UTC), e) == []
    assert ids(second.astimezone(UTC) - ONE, e) == ["e1"]


def test_across_midnight() -> None:
    midnight = datetime(2026, 12, 22, 0, 0, tzinfo=UTC)
    assert ids(midnight - ONE, event(start=midnight)) == ["e1"]
