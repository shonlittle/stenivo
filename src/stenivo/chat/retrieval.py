"""Choose what to send when asking across meetings (M12, D22). Pure: no I/O.

The search returns scored transcript lines and meeting-field matches. Here
we rank the meetings, cut each one's transcript down to the matching lines
plus a few neighbours (merged when they touch), and share a word budget
between the meetings so one long meeting can't crowd out the others.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from stenivo.domain.library_chat import ThreadFilters
from stenivo.notes.validate import SegmentRef
from stenivo.storage.library_chat import MeetingHit, MeetingInfo, SearchScope, SegmentHit
from stenivo.storage.notes import count_words

#: Meetings read per question.
MAX_MEETINGS = 12
#: Words of transcript and summary sent per question (about 40k tokens).
WORD_BUDGET = 30_000
#: Lines kept either side of a matching line.
NEIGHBOURS = 2
#: A summary longer than this is shortened.
SUMMARY_WORDS = 300
#: Meeting-field matches (title, notes, summary) count double, as in History search.
MEETING_WEIGHT = 2.0
#: How many of a meeting's best lines add up to its score.
TOP_LINES = 3


# ------------------------------------------------------------------ dates


def parse_day(value: str | None) -> date | None:
    """A YYYY-MM-DD day from the model, or None when missing or malformed."""
    if not value:
        return None
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def scope_for(
    filters: ThreadFilters, plan_from: date | None, plan_to: date | None
) -> SearchScope | None:
    """The thread's filters narrowed by the question's dates; None when they don't overlap.

    Days are the user's local days (the server runs on the user's Mac).
    """
    lo = max((d for d in (filters.date_from, plan_from) if d), default=None)
    hi = min((d for d in (filters.date_to, plan_to) if d), default=None)
    if lo and hi and lo > hi:
        return None
    return SearchScope(
        start=_local_midnight(lo) if lo else None,
        end=_local_midnight(hi + timedelta(days=1)) if hi else None,
        meeting_type=filters.meeting_type,
    )


def _local_midnight(day: date) -> datetime:
    return datetime.combine(day, time.min).astimezone().astimezone(UTC)


# ---------------------------------------------------------------- ranking


@dataclass(frozen=True)
class Ranked:
    meeting_ids: list[str]  # best first, at most ``max_meetings``
    line_scores: dict[int, float]  # segment id -> best score across queries
    left_out: int  # matching meetings beyond the cap


def rank(
    segment_hits: Iterable[SegmentHit],
    meeting_hits: Iterable[MeetingHit],
    *,
    max_meetings: int = MAX_MEETINGS,
) -> Ranked:
    line_scores: dict[int, float] = {}
    lines_by_meeting: dict[str, dict[int, float]] = {}
    for hit in segment_hits:
        lines = lines_by_meeting.setdefault(hit.meeting_id, {})
        lines[hit.segment_id] = max(lines.get(hit.segment_id, 0.0), hit.score)
        line_scores[hit.segment_id] = max(line_scores.get(hit.segment_id, 0.0), hit.score)
    field_scores: dict[str, float] = {}
    for hit in meeting_hits:
        field_scores[hit.meeting_id] = max(field_scores.get(hit.meeting_id, 0.0), hit.score)

    scores: dict[str, float] = {}
    for meeting_id in lines_by_meeting.keys() | field_scores.keys():
        best = sorted(lines_by_meeting.get(meeting_id, {}).values(), reverse=True)[:TOP_LINES]
        scores[meeting_id] = sum(best) + MEETING_WEIGHT * field_scores.get(meeting_id, 0.0)
    ordered = sorted(scores, key=lambda mid: (-scores[mid], mid))
    return Ranked(
        meeting_ids=ordered[:max_meetings],
        line_scores=line_scores,
        left_out=max(0, len(ordered) - max_meetings),
    )


# ---------------------------------------------------------------- windows


@dataclass(frozen=True)
class Window:
    lines: tuple[tuple[SegmentRef, int], ...]
    score: float

    @property
    def words(self) -> int:
        return sum(count_words(seg.text) for seg, _ in self.lines)


def windows(
    transcript: Sequence[tuple[SegmentRef, int]],
    line_scores: dict[int, float],
    *,
    neighbours: int = NEIGHBOURS,
) -> list[Window]:
    """Matching lines with their neighbours, merged when they touch, best first."""
    spans: list[list[int]] = []  # [first index, last index]
    for index, (segment, _) in enumerate(transcript):
        if segment.id not in line_scores:
            continue
        lo, hi = max(0, index - neighbours), min(len(transcript) - 1, index + neighbours)
        if spans and lo <= spans[-1][1] + 1:
            spans[-1][1] = max(spans[-1][1], hi)
        else:
            spans.append([lo, hi])
    found = [
        Window(
            lines=tuple(transcript[lo : hi + 1]),
            score=max(line_scores.get(seg.id, 0.0) for seg, _ in transcript[lo : hi + 1]),
        )
        for lo, hi in spans
    ]
    return sorted(found, key=lambda w: (-w.score, w.lines[0][0].id))


# ---------------------------------------------------------------- packing


@dataclass(frozen=True)
class Candidate:
    info: MeetingInfo
    windows: list[Window]  # best first


@dataclass(frozen=True)
class PackedMeeting:
    info: MeetingInfo
    summary: str
    lines: list[tuple[SegmentRef, int]]  # in transcript order
    gaps: frozenset[int]  # segment ids that follow left-out lines


@dataclass(frozen=True)
class Packed:
    meetings: list[PackedMeeting]
    dropped_windows: int  # matching passages that didn't fit the budget

    @property
    def segment_ids(self) -> set[int]:
        return {seg.id for meeting in self.meetings for seg, _ in meeting.lines}


def shorten(text: str, max_words: int = SUMMARY_WORDS) -> str:
    words = text.split()
    if len(words) <= max_words:
        return text.strip()
    return " ".join(words[:max_words]) + " …"


def pack(candidates: Sequence[Candidate], *, budget: int = WORD_BUDGET) -> Packed:
    """Share ``budget`` words fairly: summaries first, then one passage per meeting per round."""
    left = budget
    summaries: list[str] = []
    for candidate in candidates:
        summary = shorten(candidate.info.summary)
        size = count_words(summary)
        if size > left:
            summary, size = "", 0
        summaries.append(summary)
        left -= size

    chosen: list[list[Window]] = [[] for _ in candidates]
    queues = [list(c.windows) for c in candidates]
    dropped = 0
    while any(queues):
        for index, queue in enumerate(queues):
            if not queue:
                continue
            window = queue.pop(0)
            if window.words <= left:
                chosen[index].append(window)
                left -= window.words
            else:
                dropped += 1

    meetings: list[PackedMeeting] = []
    for candidate, summary, picked in zip(candidates, summaries, chosen, strict=True):
        ordered = sorted(picked, key=lambda w: w.lines[0][0].id)
        lines: list[tuple[SegmentRef, int]] = []
        gaps: set[int] = set()
        for window in ordered:
            if lines:
                gaps.add(window.lines[0][0].id)
            lines.extend(window.lines)
        if summary or lines:
            meetings.append(PackedMeeting(candidate.info, summary, lines, frozenset(gaps)))
    return Packed(meetings=meetings, dropped_windows=dropped)
