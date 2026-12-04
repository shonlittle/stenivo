"""Builders shared by the notes tests."""

from __future__ import annotations

from stenivo.domain.enums import ActionStatus, NoteKind, NoteOrigin
from stenivo.domain.notes import NoteItemView
from stenivo.notes.validate import SegmentRef


def item(
    item_id: int,
    kind: NoteKind = NoteKind.DECISION,
    text: str = "Ship the beta on Friday",
    *,
    evidence: list[int] | None = None,
    locked: bool = False,
    deleted: bool = False,
    owner: str | None = None,
) -> NoteItemView:
    return NoteItemView(
        id=item_id,
        kind=kind,
        text=text,
        origin=NoteOrigin.AI,
        status=ActionStatus.OPEN if kind is NoteKind.ACTION_ITEM else None,
        owner=owner,
        locked=locked,
        deleted=deleted,
        evidence=evidence or [1],
    )


def segs(*rows: tuple[int, str, str]) -> dict[int, SegmentRef]:
    return {sid: SegmentRef(sid, speaker, text) for sid, speaker, text in rows}
