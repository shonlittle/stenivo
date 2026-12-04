"""Merge a validated delta into the current notes without duplicates.

Pure and deterministic, so it is unit- and property-tested. Rules:

- a new item that matches an existing item of the same kind (normalised
  token similarity ≥ ``SIMILARITY``) is not added; its evidence (and a newly
  stated owner/due date) is merged into the existing item instead;
- a match against a locked (user-edited) or deleted (tombstoned) item drops
  the new item: the AI can neither change nor resurrect what the user touched;
- new items are also deduplicated against each other within one delta;
- changes to locked or deleted items are discarded (also checked in
  ``validate``, repeated here because merge must be safe on its own).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace

from rapidfuzz import fuzz

from stenivo.domain.enums import ActionStatus, NoteKind, NoteOrigin
from stenivo.domain.notes import NoteItemView
from stenivo.notes.validate import CleanDelta, NewNote, NoteChange

SIMILARITY = 85.0
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_STOP_WORD_LIST = (
    "a an and are as at be by for from has have i in is it its of on or that the this "
    "to was we were will with our us you they he she them ll s re ve d m t"
)
STOP_WORDS = frozenset(_STOP_WORD_LIST.split())


def normalise(text: str) -> str:
    words = [w for w in _WORD.findall(text.casefold()) if w not in STOP_WORDS]
    return " ".join(words)


def similar(a: str, b: str) -> bool:
    """Same point in different words? Conservative for very short texts."""
    na, nb = normalise(a), normalise(b)
    if not na or not nb:
        return a.strip().casefold() == b.strip().casefold()
    if fuzz.token_sort_ratio(na, nb) >= SIMILARITY:
        return True
    # Subset matches ("ship Friday" vs "ship the beta on Friday") only when the
    # shorter text is long enough to be distinctive.
    shorter = min(len(na.split()), len(nb.split()))
    return shorter >= 4 and fuzz.token_set_ratio(na, nb) >= 92.0


@dataclass
class MergePlan:
    creates: list[NewNote] = field(default_factory=list[NewNote])
    changes: list[NoteChange] = field(default_factory=list[NoteChange])
    merged: int = 0  # adds folded into existing items
    blocked: int = 0  # adds or changes stopped by a lock or tombstone

    @property
    def empty(self) -> bool:
        return not self.creates and not self.changes


def _combine(a: NoteChange, b: NoteChange) -> NoteChange:
    return NoteChange(
        id=a.id,
        add_evidence=tuple(dict.fromkeys(a.add_evidence + b.add_evidence)),
        text=b.text or a.text,
        owner=b.owner or a.owner,
        due_text=b.due_text or a.due_text,
        status=b.status or a.status,
        resolution=b.resolution or a.resolution,
    )


def plan_merge(delta: CleanDelta, items: Iterable[NoteItemView]) -> MergePlan:
    existing = list(items)
    by_id = {item.id: item for item in existing}
    plan = MergePlan()
    changes: dict[int, NoteChange] = {}

    def add_change(change: NoteChange) -> None:
        previous = changes.get(change.id)
        changes[change.id] = change if previous is None else _combine(previous, change)

    for change in delta.changes:
        target = by_id.get(change.id)
        if target is None or target.locked or target.deleted:
            plan.blocked += 1
            continue
        add_change(change)

    for new in delta.adds:
        match = next(
            (i for i in existing if i.kind is new.kind and similar(i.text, new.text)), None
        )
        if match is not None:
            if match.locked or match.deleted:
                plan.blocked += 1
                continue
            add_change(
                NoteChange(
                    id=match.id,
                    add_evidence=new.evidence,
                    # Fill, never overwrite, an owner or due date.
                    owner=new.owner if new.owner and not match.owner else None,
                    due_text=new.due_text if new.due_text and not match.due_text else None,
                )
            )
            plan.merged += 1
            continue
        twin = next(
            (
                idx
                for idx, c in enumerate(plan.creates)
                if c.kind is new.kind and similar(c.text, new.text)
            ),
            None,
        )
        if twin is not None:
            first = plan.creates[twin]
            plan.creates[twin] = replace(
                first,
                evidence=tuple(dict.fromkeys(first.evidence + new.evidence)),
                owner=first.owner or new.owner,
                due_text=first.due_text or new.due_text,
            )
            plan.merged += 1
            continue
        plan.creates.append(new)

    # Drop no-op changes (e.g. only evidence the item already has).
    for change in changes.values():
        target = by_id[change.id]
        new_evidence = tuple(e for e in change.add_evidence if e not in target.evidence)
        trimmed = replace(
            change,
            add_evidence=new_evidence,
            text=change.text if change.text and change.text != target.text else None,
            owner=change.owner if change.owner and change.owner != target.owner else None,
            due_text=change.due_text
            if change.due_text and change.due_text != target.due_text
            else None,
            status=change.status if change.status and change.status != target.status else None,
            resolution=change.resolution
            if change.resolution and change.resolution != target.resolution
            else None,
        )
        if trimmed != NoteChange(id=change.id):
            plan.changes.append(trimmed)
    return plan


def apply_plan(items: list[NoteItemView], plan: MergePlan, *, next_id: int) -> list[NoteItemView]:
    """Apply a plan in memory (storage does the same in SQL). Used by tests and fakes."""
    out = {item.id: item.model_copy() for item in items}
    for change in plan.changes:
        item = out[change.id]
        out[change.id] = item.model_copy(
            update={
                "evidence": item.evidence
                + [e for e in change.add_evidence if e not in item.evidence],
                "text": change.text or item.text,
                "owner": change.owner or item.owner,
                "due_text": change.due_text or item.due_text,
                "status": change.status or item.status,
                "resolution": change.resolution or item.resolution,
                "revision": item.revision + 1,
            }
        )
    for offset, new in enumerate(plan.creates):
        new_id = next_id + offset
        out[new_id] = NoteItemView(
            id=new_id,
            kind=new.kind,
            text=new.text,
            origin=NoteOrigin.AI,
            status=ActionStatus.OPEN if new.kind is NoteKind.ACTION_ITEM else None,
            owner=new.owner,
            due_text=new.due_text,
            evidence=list(new.evidence),
        )
    return list(out.values())
