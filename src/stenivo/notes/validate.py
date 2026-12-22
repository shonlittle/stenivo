"""Check the model's notes delta against the transcript before it touches notes.

The model's output is untrusted. This module enforces, deterministically:

- every new item cites at least one segment that exists in this meeting;
- updates and resolutions reference existing, unlocked, undeleted items;
- an owner or due date survives only if the cited segments explicitly state
  it ("no invented facts"); otherwise it becomes null. This guard is lexical:
  it guarantees the name or date was *said* in the evidence, while the prompt
  asks the model to use it only when it is the owner or deadline;
- text is trimmed and length-limited, and loses any [seg:N] tag the model copied
  into it (citations belong in ``evidence``).
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field

from stenivo.domain.enums import ActionStatus, NoteKind
from stenivo.domain.notes import NoteItemView
from stenivo.notes.schemas import NotesDelta

MAX_TEXT = 500
MAX_FIELD = 120
_REF = re.compile(r"^n(\d{1,12})$")
_SPACE = re.compile(r"\s+")
_SEG_TAG = re.compile(r"\s*\[seg:\d+[^\]]*\]")
# "I'll", "I will", "I can", "I'm going to", "let me" - a speaker taking a task.
_FIRST_PERSON_COMMITMENT = re.compile(
    r"\b(i['\u2019]ll|i will|i can|i['\u2019]m going to|i am going to|let me)\b", re.IGNORECASE
)


@dataclass(frozen=True)
class SegmentRef:
    id: int
    speaker_label: str
    text: str


@dataclass(frozen=True)
class NewNote:
    kind: NoteKind
    text: str
    evidence: tuple[int, ...]
    owner: str | None = None
    due_text: str | None = None


@dataclass(frozen=True)
class NoteChange:
    id: int
    add_evidence: tuple[int, ...] = ()
    text: str | None = None
    owner: str | None = None
    due_text: str | None = None
    status: ActionStatus | None = None
    resolution: str | None = None


@dataclass
class CleanDelta:
    rolling_summary: str
    adds: list[NewNote] = field(default_factory=list[NewNote])
    changes: list[NoteChange] = field(default_factory=list[NoteChange])
    dropped: int = 0  # items rejected by validation (counted, never logged)


def _clean(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    value = _SPACE.sub(" ", _SEG_TAG.sub("", value)).strip()
    return value[:limit] if value else None


def _fold(value: str) -> str:
    return _SPACE.sub(" ", value).casefold().strip()


def is_stated(value: str, cited: Iterable[SegmentRef]) -> bool:
    """True when ``value`` (an owner or due date) is explicitly in the cited speech.

    A name must appear as whole words in a cited segment. A speaker label
    ("Me", "Others") counts as named when that speaker commits in the first
    person ("I'll send it"). A due date must appear verbatim (case-insensitive).
    """
    needle = _fold(value)
    if not needle:
        return False
    pattern = re.compile(rf"(?<!\w){re.escape(needle)}(?!\w)")
    for segment in cited:
        if pattern.search(_fold(segment.text)):
            return True
        if needle == _fold(segment.speaker_label) and _FIRST_PERSON_COMMITMENT.search(segment.text):
            return True
    return False


def parse_ref(ref: str) -> int | None:
    match = _REF.match(ref.strip().casefold())
    return int(match.group(1)) if match else None


def validate_delta(
    delta: NotesDelta,
    items: Iterable[NoteItemView],
    segments: Mapping[int, SegmentRef],
    *,
    kinds: Collection[NoteKind] | None = None,
) -> CleanDelta:
    """Return only what the transcript supports. ``segments`` = citable segments.

    ``kinds``: the template's sections; new items of other kinds are dropped.
    """
    by_id = {item.id: item for item in items}
    clean = CleanDelta(rolling_summary=_clean(delta.rolling_summary, 3000) or "")

    def evidence(ids: Iterable[int]) -> tuple[int, ...]:
        return tuple(dict.fromkeys(i for i in ids if i in segments))

    def stated_or_none(value: str | None, cited: tuple[int, ...]) -> str | None:
        value = _clean(value, MAX_FIELD)
        if value is None:
            return None
        return value if is_stated(value, (segments[i] for i in cited)) else None

    for add in delta.add:
        cited = evidence(add.evidence)
        text = _clean(add.text, MAX_TEXT)
        if not cited or text is None or (kinds is not None and add.kind not in kinds):
            clean.dropped += 1
            continue
        is_action = add.kind is NoteKind.ACTION_ITEM
        clean.adds.append(
            NewNote(
                kind=add.kind,
                text=text,
                evidence=cited,
                owner=stated_or_none(add.owner, cited) if is_action else None,
                due_text=stated_or_none(add.due_text, cited) if is_action else None,
            )
        )

    for upd in delta.update:
        item_id = parse_ref(upd.id)
        target = by_id.get(item_id) if item_id is not None else None
        cited = evidence(upd.evidence)
        if target is None or target.locked or target.deleted or not cited:
            clean.dropped += 1
            continue
        is_action = target.kind is NoteKind.ACTION_ITEM
        clean.changes.append(
            NoteChange(
                id=target.id,
                add_evidence=cited,
                text=_clean(upd.text, MAX_TEXT),
                owner=stated_or_none(upd.owner, cited) if is_action else None,
                due_text=stated_or_none(upd.due_text, cited) if is_action else None,
                status=ActionStatus(upd.status) if is_action and upd.status else None,
            )
        )

    for res in delta.resolve:
        item_id = parse_ref(res.id)
        target = by_id.get(item_id) if item_id is not None else None
        cited = evidence(res.evidence)
        resolution = _clean(res.resolution, MAX_TEXT)
        if (
            target is None
            or target.locked
            or target.deleted
            or not cited
            or resolution is None
            or target.kind not in (NoteKind.OPEN_QUESTION, NoteKind.RISK)
        ):
            clean.dropped += 1
            continue
        clean.changes.append(NoteChange(id=target.id, add_evidence=cited, resolution=resolution))
    return clean
