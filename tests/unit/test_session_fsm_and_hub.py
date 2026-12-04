from __future__ import annotations

import pytest

from stenivo.domain.enums import MeetingStatus as S
from stenivo.domain.session import (
    TRANSITIONS,
    InvalidTransitionError,
    allowed_actions,
    next_status,
)
from stenivo.session.hub import QUEUE_SIZE, EventHub


@pytest.mark.parametrize(
    ("status", "action", "expected"),
    [
        (S.DRAFT, "start", S.RECORDING),
        (S.INTERRUPTED, "start", S.RECORDING),
        (S.RECORDING, "pause", S.PAUSED),
        (S.PAUSED, "resume", S.RECORDING),
        (S.RECORDING, "stop", S.FINALIZING),
        (S.PAUSED, "stop", S.FINALIZING),
        (S.FINALIZING, "complete", S.COMPLETED),
        (S.FINALIZING, "fail", S.NEEDS_ATTENTION),
        (S.INTERRUPTED, "finish", S.FINALIZING),
        (S.NEEDS_ATTENTION, "finish", S.FINALIZING),
    ],
)
def test_allowed_transitions(status: S, action: str, expected: S) -> None:
    assert next_status(status, action) is expected  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("status", "action"),
    [
        (S.DRAFT, "pause"),
        (S.DRAFT, "stop"),
        (S.RECORDING, "start"),
        (S.PAUSED, "pause"),
        (S.COMPLETED, "start"),
        (S.COMPLETED, "stop"),
        (S.FINALIZING, "start"),
        (S.INTERRUPTED, "resume"),
    ],
)
def test_illegal_transitions_are_refused(status: S, action: str) -> None:
    with pytest.raises(InvalidTransitionError, match=status.value):
        next_status(status, action)  # type: ignore[arg-type]


def test_every_status_is_reachable_and_completed_is_terminal() -> None:
    # INTERRUPTED is entered by crash recovery, not by an action.
    reachable = {S.DRAFT, S.INTERRUPTED} | set(TRANSITIONS.values())
    assert reachable == set(S)
    assert allowed_actions(S.COMPLETED) == []
    assert allowed_actions(S.FINALIZING) == []  # complete/fail are the app's, not the user's
    assert allowed_actions(S.NEEDS_ATTENTION) == ["finish"]
    assert set(allowed_actions(S.RECORDING)) == {"pause", "stop"}


# ------------------------------------------------------------------------ hub


async def test_hub_numbers_events_and_fans_out_per_meeting() -> None:
    hub = EventHub()
    a1, a2, b = hub.subscribe("a"), hub.subscribe("a"), hub.subscribe("b")
    hub.publish("a", {"type": "x"})
    hub.publish("b", {"type": "y"})
    hub.publish("a", {"type": "z"})
    assert [a1.queue.get_nowait()["seq"], a1.queue.get_nowait()["seq"]] == [1, 3]
    assert a2.queue.qsize() == 2
    assert b.queue.get_nowait() == {"type": "y", "seq": 2, "meeting_id": "b"}
    hub.unsubscribe(a1)
    hub.publish("a", {"type": "w"})
    assert a1.queue.qsize() == 0
    assert hub.subscriber_count("a") == 1


async def test_slow_client_loses_only_levels_then_is_resynced() -> None:
    hub = EventHub()
    sub = hub.subscribe("m")
    for _ in range(QUEUE_SIZE):
        hub.publish("m", {"type": "audio.level"})
    hub.publish("m", {"type": "audio.level"})  # dropped silently
    assert not sub.stale
    hub.publish("m", {"type": "transcript.final"})  # can't be dropped
    assert sub.stale
    items = [sub.queue.get_nowait() for _ in range(sub.queue.qsize())]
    assert items[-1] == {"type": "resync"}
    hub.publish("m", {"type": "transcript.final"})
    assert sub.queue.qsize() == 0
