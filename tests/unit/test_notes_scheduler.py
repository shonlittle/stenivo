"""Trigger timing with a fake clock."""

from __future__ import annotations

from stenivo.notes.scheduler import BACKOFF_MAX, BACKOFF_START, NotesTrigger


def trigger(**kw: float) -> NotesTrigger:
    return NotesTrigger(interval=90, min_words=150, last_run_at=0.0, **kw)  # type: ignore[arg-type]


def test_needs_time_and_words() -> None:
    t = trigger()
    t.add_words(200)
    assert not t.due(89)
    assert t.due(90)
    t = trigger()
    t.add_words(100)
    assert not t.due(120)  # too few words...
    assert t.due(270)  # ...until they've waited three intervals


def test_nothing_new_never_runs() -> None:
    assert not trigger().due(10_000)


def test_refresh_runs_now_and_coalesces_while_in_flight() -> None:
    t = trigger()
    t.add_words(10)
    t.request_refresh()
    assert t.due(1)
    assert t.begin() == 10
    t.request_refresh()
    t.request_refresh()
    t.add_words(500)
    assert not t.due(500)  # single flight
    t.succeeded(30, has_more=False)
    assert t.due(30)  # one coalesced follow-up
    t.begin()
    t.succeeded(31, has_more=False)
    assert not t.due(32)


def test_capped_window_continues_immediately() -> None:
    t = trigger()
    t.add_words(5000)
    t.begin()
    t.succeeded(100, has_more=True)
    assert t.due(100)


def test_failures_back_off_and_keep_words() -> None:
    t = trigger()
    t.add_words(300)
    words = t.begin()
    delay = t.failed(100, words, retryable=True)
    assert delay == BACKOFF_START
    assert t.pending_words == 300
    assert not t.due(100 + delay - 1)
    assert t.due(100 + delay)
    for _ in range(10):
        delay = t.failed(500, t.begin(), retryable=True)
    assert delay == BACKOFF_MAX
    t.succeeded(1000, has_more=False)
    assert t.failures == 0
