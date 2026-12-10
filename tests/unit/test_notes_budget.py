"""The discussion-point budget: topics, not one item per remark."""

from __future__ import annotations

import pytest

from stenivo.domain.enums import NoteKind
from stenivo.domain.notes import NoteItemView
from stenivo.domain.template import GENERAL_TEMPLATE
from stenivo.notes.budget import (
    MAX_TOPICS,
    MIN_TOPICS,
    SLACK,
    budget_text,
    discussion_count,
    discussion_room,
    discussion_target,
)
from stenivo.notes.final_prompts import final_system_prompt, final_user_message
from stenivo.notes.merge import plan_merge
from stenivo.notes.prompts import system_prompt, user_message
from stenivo.notes.validate import CleanDelta, NewNote, SegmentRef
from tests.notes_helpers import item

MINUTE = 60_000


@pytest.mark.parametrize(
    ("minutes", "target"),
    [(0, MIN_TOPICS), (10, MIN_TOPICS), (30, 5), (63, 10), (180, MAX_TOPICS)],
)
def test_target_grows_with_meeting_length_within_bounds(minutes: int, target: int) -> None:
    assert discussion_target(minutes * MINUTE) == target


def points(n: int, *, deleted: int = 0) -> list[NoteItemView]:
    return [
        item(i, NoteKind.DISCUSSION_POINT, f"Topic number {i}", deleted=i <= deleted)
        for i in range(1, n + 1)
    ] + [item(100, NoteKind.RISK, "A risk")]


def test_room_counts_only_visible_discussion_points() -> None:
    items = points(12, deleted=2)
    assert discussion_count(items) == 10
    assert discussion_room(items, 63 * MINUTE) == 10 + SLACK - 10
    assert discussion_room(points(30), 63 * MINUTE) == 0


def test_plan_merge_refuses_new_discussion_points_over_the_cap() -> None:
    adds = [
        NewNote(NoteKind.DISCUSSION_POINT, f"Brand new subject {word}", (5,))
        for word in ("alpha", "bravo", "charlie")
    ] + [NewNote(NoteKind.DECISION, "Ship on Friday", (5,))]
    existing = [item(1, NoteKind.DISCUSSION_POINT, "Topic number one about hiring")]
    plan = plan_merge(CleanDelta("s", adds=adds), existing, discussion_room=1)
    kinds = [c.kind for c in plan.creates]
    assert kinds == [NoteKind.DISCUSSION_POINT, NoteKind.DECISION]
    assert plan.capped == 2
    # No room given: no cap (the post-meeting pass merges instead).
    assert plan_merge(CleanDelta("s", adds=adds), existing).capped == 0


def test_adds_that_match_an_existing_topic_still_merge_when_full() -> None:
    existing = [item(1, NoteKind.DISCUSSION_POINT, "Hiring plan for the platform team")]
    adds = [NewNote(NoteKind.DISCUSSION_POINT, "Hiring plan for the platform team", (9,))]
    plan = plan_merge(CleanDelta("s", adds=adds), existing, discussion_room=0)
    assert plan.capped == 0
    assert plan.merged == 1


def test_prompts_explain_topics_and_carry_the_budget() -> None:
    assert "Discussion points are topics" in system_prompt(GENERAL_TEMPLATE)
    assert "Discussion points are topics" in final_system_prompt(GENERAL_TEMPLATE)
    items = points(7)
    window = [(SegmentRef(1, "Me", "Hello"), 30 * MINUTE)]
    user = user_message(items=items, rolling_summary="", window=window, participants=[])
    assert budget_text(items, 30 * MINUTE) in user
    assert "Meeting time so far: 30 min. Discussion points so far: 7; about 5 suit" in user
    final = final_user_message(
        items=items,
        participants=[],
        manual_notes="",
        transcript="[seg:1 00:00:00 Me] Hello",
        digests=None,
        duration_ms=63 * MINUTE,
    )
    assert "Meeting length: 63 min. Discussion points now: 7; about 10 suit" in final
