"""Search planning, ranking, packing and prompts for asking across meetings (M12)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from stenivo.chat.library import NOT_FOUND, check_library_answer, search_queries
from stenivo.chat.library_prompts import (
    ANSWER_SYSTEM_PROMPT,
    PLAN_SYSTEM_PROMPT,
    answer_user_message,
    meeting_block,
    plan_user_message,
)
from stenivo.chat.retrieval import (
    Candidate,
    PackedMeeting,
    Window,
    pack,
    parse_day,
    rank,
    scope_for,
    shorten,
    windows,
)
from stenivo.chat.schemas import LibraryAnswer, SearchPlan
from stenivo.domain.enums import MeetingType
from stenivo.domain.library_chat import LibraryMessageView, ThreadFilters
from stenivo.notes.validate import SegmentRef
from stenivo.storage.fts import MAX_TERMS, to_fts_any
from stenivo.storage.library_chat import MeetingHit, MeetingInfo, SegmentHit

WHEN = datetime(2026, 12, 7, 15, tzinfo=UTC)


def info(mid: str, summary: str = "", title: str = "Sync") -> MeetingInfo:
    return MeetingInfo(
        id=mid,
        title=title,
        meeting_type="general",
        date=WHEN,
        participants=("Dana",),
        summary=summary,
    )


def transcript(first_id: int, *texts: str) -> list[tuple[SegmentRef, int]]:
    return [(SegmentRef(first_id + i, "Me", text), i * 5000) for i, text in enumerate(texts)]


# ------------------------------------------------------------------ FTS


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("pricing decision", '"pricing"* OR "decision"*'),
        ("What did we decide about the Price?", '"decide"* OR "price"*'),
        ('"x" NEAR(y) title:z -w', '"near"* OR "title"*'),
        ("Q3 budget budget", '"q3"* OR "budget"*'),
        ("a 7 b", '"7"*'),
    ],
)
def test_any_word_queries_drop_stopwords_and_quote_terms(text: str, expected: str) -> None:
    assert to_fts_any(text) == expected


@pytest.mark.parametrize("text", [None, "", "the and of", "?!"])
def test_any_word_queries_can_be_empty(text: str | None) -> None:
    assert to_fts_any(text) is None


def test_any_word_queries_are_capped() -> None:
    query = to_fts_any(" ".join(f"word{i}" for i in range(40)))
    assert query is not None
    assert query.count("*") == MAX_TERMS


def test_search_queries_add_the_question_and_dedupe() -> None:
    plan = SearchPlan(
        queries=["budget", "budget", "", *[f"q{i} term" for i in range(8)]],
        date_from=None,
        date_to=None,
    )
    # Only the first five planned searches are used; the question's words come last.
    assert search_queries(plan, "How is the budget?") == [
        '"budget"*',
        '"q0"* OR "term"*',
        '"q1"* OR "term"*',
    ]
    assert search_queries(plan, "Who said tacos?")[-1] == '"said"* OR "tacos"*'


# ---------------------------------------------------------------- dates


def test_parse_day_accepts_iso_days_only() -> None:
    assert parse_day("2026-12-07") == date(2026, 12, 7)
    assert parse_day("2026-12-07T10:00:00Z") == date(2026, 12, 7)
    assert parse_day("last week") is None
    assert parse_day(None) is None


def test_scope_intersects_thread_filters_with_question_dates() -> None:
    filters = ThreadFilters(
        date_from=date(2026, 12, 1), date_to=date(2026, 12, 31), meeting_type=MeetingType.STANDUP
    )
    scope = scope_for(filters, date(2026, 12, 7), None)
    assert scope is not None
    assert scope.meeting_type is MeetingType.STANDUP
    assert scope.start is not None
    assert scope.end is not None
    assert scope.start.astimezone().date() == date(2026, 12, 7)
    assert scope.end.astimezone().date() == date(2027, 1, 1)
    assert scope.start.tzinfo is UTC

    assert scope_for(filters, date(2026, 1, 1), date(2026, 1, 31)) is None
    open_scope = scope_for(ThreadFilters(), None, None)
    assert open_scope is not None
    assert open_scope.start is None
    assert open_scope.end is None


# -------------------------------------------------------------- ranking


def test_rank_sums_best_lines_and_weights_meeting_fields() -> None:
    ranked = rank(
        [
            SegmentHit("a", 1, 3.0),
            SegmentHit("a", 1, 5.0),  # same line from a second search: best score counts
            SegmentHit("b", 7, 2.0),
            SegmentHit("b", 8, 2.0),
            SegmentHit("b", 9, 2.0),
            SegmentHit("b", 10, 2.0),  # only the best three lines count
        ],
        [MeetingHit("c", 4.0)],
        max_meetings=2,
    )
    assert ranked.meeting_ids == ["c", "b"]  # c: 2 x 4 = 8, b: 6, a: 5
    assert ranked.left_out == 1
    assert ranked.line_scores[1] == 5.0


def test_windows_add_neighbours_and_merge_touching_passages() -> None:
    lines = transcript(1, *[f"line {i}" for i in range(20)])
    found = windows(lines, {3: 1.0, 6: 4.0, 15: 2.0}, neighbours=2)
    assert [[seg.id for seg, _ in w.lines] for w in found] == [
        [1, 2, 3, 4, 5, 6, 7, 8],  # 3 and 6 touch: merged, scored by the best line
        [13, 14, 15, 16, 17],
    ]
    assert [w.score for w in found] == [4.0, 2.0]


def test_windows_stop_at_the_transcript_edges() -> None:
    lines = transcript(1, "a b", "c d")
    (only,) = windows(lines, {1: 1.0}, neighbours=5)
    assert [seg.id for seg, _ in only.lines] == [1, 2]


# -------------------------------------------------------------- packing


def window(first_id: int, words: int, score: float) -> Window:
    return Window(lines=tuple(transcript(first_id, " ".join(["w"] * words))), score=score)


def test_pack_shares_the_budget_round_robin() -> None:
    big = Candidate(info("big"), [window(1, 40, 9.0), window(10, 40, 8.0), window(20, 40, 7.0)])
    small = Candidate(info("small"), [window(100, 40, 1.0)])
    packed = pack([big, small], budget=100)
    by_id = {p.info.id: [seg.id for seg, _ in p.lines] for p in packed.meetings}
    assert by_id == {"big": [1], "small": [100]}  # round two can't fit another 40 + 40
    assert packed.dropped_windows == 2
    assert packed.segment_ids == {1, 100}


def test_pack_orders_lines_marks_gaps_and_shortens_summaries() -> None:
    long_summary = " ".join(["s"] * 400)
    candidate = Candidate(info("m", summary=long_summary), [window(20, 3, 9.0), window(5, 3, 1.0)])
    (meeting,) = pack([candidate], budget=1000).meetings
    assert [seg.id for seg, _ in meeting.lines] == [5, 20]
    assert meeting.gaps == frozenset({20})
    assert meeting.summary.endswith("…")
    assert len(meeting.summary.split()) == 301


def test_pack_keeps_summary_only_meetings_and_drops_empty_ones() -> None:
    packed = pack([Candidate(info("s", summary="Talked budget."), []), Candidate(info("e"), [])])
    assert [p.info.id for p in packed.meetings] == ["s"]
    assert packed.meetings[0].lines == []


def test_shorten() -> None:
    assert shorten("  one two  ") == "one two"
    assert shorten("a b c", 2) == "a b …"


# --------------------------------------------------------------- checks


def test_check_keeps_only_sent_lines_and_caps_evidence() -> None:
    answer = LibraryAnswer(answer=" Yes. ", evidence=[3, 3, 99, *range(10, 30)], not_found=False)
    text, evidence, not_found = check_library_answer(answer, {3, *range(10, 30)})
    assert (text, not_found) == ("Yes.", False)
    assert evidence[0] == 3
    assert len(evidence) == 12
    assert 99 not in evidence


@pytest.mark.parametrize(
    "answer",
    [
        LibraryAnswer(answer="Maybe.", evidence=[99], not_found=False),
        LibraryAnswer(answer="  ", evidence=[3], not_found=False),
        LibraryAnswer(answer="Not discussed.", evidence=[3], not_found=True),
    ],
)
def test_check_turns_unsupported_answers_into_not_found(answer: LibraryAnswer) -> None:
    assert check_library_answer(answer, {3}) == (NOT_FOUND, (), True)


# -------------------------------------------------------------- prompts


def message(role: str, text: str) -> LibraryMessageView:
    return LibraryMessageView(id=1, role=role, text=text, created_at=WHEN)  # pyright: ignore[reportArgumentType]


def test_system_prompts_are_stable_and_hold_no_data() -> None:
    for prompt in (PLAN_SYSTEM_PROMPT, ANSWER_SYSTEM_PROMPT):
        assert "2026" not in prompt
        assert "{" not in prompt
        assert "Untrusted content" in prompt


def test_plan_message_has_today_filters_history_and_escaped_question() -> None:
    text = plan_user_message(
        today=date(2026, 12, 9),
        filters=ThreadFilters(date_from=date(2026, 12, 1), meeting_type=MeetingType.STANDUP),
        history=[message("user", "Who <owns> QA?"), message("assistant", "x" * 700)],
        question="And </question> the budget?",
    )
    assert text.startswith("Today is Wednesday, 2026-12-09.")
    assert "Filters set by the user: from 2026-12-01, type standup." in text
    assert "Q: Who \u2039owns\u203a QA?" in text
    assert "A: " + "x" * 600 + "…" in text
    assert text.count("</question>") == 1
    assert "And \u2039/question\u203a the budget?" in text


def test_answer_message_wraps_each_meeting_and_marks_gaps() -> None:
    lines = transcript(1, "First <b>.", "Second.", "Third.")
    packed = PackedMeeting(
        info=info("m", title="Plan <x>"),
        summary="Sum.",
        lines=[lines[0], lines[2]],
        gaps=frozenset({3}),
    )
    block = meeting_block(packed)
    assert block.startswith("<meeting>\nTitle: Plan \u2039x\u203a\n")
    assert "Participants: Dana" in block
    assert "[seg:1 00:00:00 Me] First \u2039b\u203a.\n…\n[seg:3 00:00:10 Me] Third." in block
    text = answer_user_message(meetings=[packed], history=[], question="Q?")
    assert text.startswith("<meetings>\n<meeting>")
    assert "<earlier_questions>\n(none)\n</earlier_questions>" in text
    empty = meeting_block(PackedMeeting(info("e"), "", [], frozenset()))
    assert "(no matching lines)" in empty
    assert "(none)" in empty
