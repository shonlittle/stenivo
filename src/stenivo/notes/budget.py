"""How many discussion points suit a meeting of a given length.

A real one-hour call produced 102 discussion points: each notes pass added a
few, because every remark looked like a new point. Discussion points are
meant to be *topics*. The model is told the target for the meeting so far
(in the user message, so the system prompt stays cache-stable), and the
merge step refuses new discussion points beyond a hard cap a little above
it. Pure: no I/O.
"""

from __future__ import annotations

from collections.abc import Iterable

from stenivo.domain.enums import NoteKind
from stenivo.domain.notes import NoteItemView

#: Roughly one topic per this many minutes of meeting.
MINUTES_PER_TOPIC = 6
MIN_TOPICS = 4
MAX_TOPICS = 20
#: New discussion points are refused once this many above the target.
SLACK = 4


def discussion_target(elapsed_ms: int) -> int:
    minutes = max(0, elapsed_ms) / 60_000
    return max(MIN_TOPICS, min(MAX_TOPICS, round(minutes / MINUTES_PER_TOPIC)))


def discussion_count(items: Iterable[NoteItemView]) -> int:
    return sum(1 for i in items if i.kind is NoteKind.DISCUSSION_POINT and not i.deleted)


def discussion_room(items: Iterable[NoteItemView], elapsed_ms: int) -> int:
    """How many new discussion points a pass may still add."""
    return max(0, discussion_target(elapsed_ms) + SLACK - discussion_count(items))


def budget_text(items: Iterable[NoteItemView], elapsed_ms: int) -> str:
    minutes = round(max(0, elapsed_ms) / 60_000)
    return (
        f"Meeting time so far: {minutes} min. Discussion points so far: "
        f"{discussion_count(items)}; about {discussion_target(elapsed_ms)} suit a meeting this "
        "long. Fold new talk into an existing topic unless it is clearly a new one."
    )
