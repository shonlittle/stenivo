"""Post-meeting consolidation: the model's merges and the deterministic dedupe."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from stenivo.domain.enums import NoteKind, NoteOrigin
from stenivo.domain.notes import NoteItemView
from stenivo.notes.merge import Consolidation, find_duplicates, validate_merges
from stenivo.notes.schemas import ItemMerge
from tests.notes_helpers import item


def user_item(item_id: int, text: str, kind: NoteKind = NoteKind.DECISION) -> NoteItemView:
    return item(item_id, kind, text, locked=True).model_copy(update={"origin": NoteOrigin.USER})


def test_valid_merge_is_kept() -> None:
    items = [item(1), item(2, text="Beta ships Friday"), item(3, text="Release on Friday")]
    merges = validate_merges([ItemMerge(keep="n1", duplicates=["n2", "N3"])], items)
    assert merges == [Consolidation(1, (2, 3))]


def test_unsafe_merges_are_dropped() -> None:
    items = [
        item(1),
        item(2, NoteKind.RISK, "Friday is tight"),  # other section
        item(3, locked=True),  # user edited
        item(4, deleted=True),
        user_item(5, "Ship on Friday"),
        item(6),
    ]
    proposals = [
        ItemMerge(keep="n1", duplicates=["n1", "n2", "n3", "n4", "n5", "n99", "x6"]),
        ItemMerge(keep="n404", duplicates=["n6"]),  # keep doesn't exist
        ItemMerge(keep="n4", duplicates=["n6"]),  # keep is deleted
    ]
    assert validate_merges(proposals, items) == []


def test_locked_item_can_be_kept_and_items_are_used_once() -> None:
    items = [item(1, locked=True), item(2), item(3)]
    merges = validate_merges(
        [
            ItemMerge(keep="n1", duplicates=["n2"]),
            ItemMerge(keep="n3", duplicates=["n2"]),  # n2 already folded
            ItemMerge(keep="n2", duplicates=["n3"]),  # n2 is gone
        ],
        items,
    )
    assert merges == [Consolidation(1, (2,))]


def test_find_duplicates_keeps_older_ai_item() -> None:
    items = [
        item(1, text="Ship the beta on Friday"),
        item(2, NoteKind.RISK, "Ship the beta on Friday"),
        item(3, text="We ship the beta on Friday"),
        item(4, text="Hire two designers"),
    ]
    assert find_duplicates(items) == [Consolidation(1, (3,))]


def test_find_duplicates_prefers_the_users_item() -> None:
    items = [item(1, text="Ship the beta on Friday"), user_item(2, "Ship the beta Friday")]
    assert find_duplicates(items) == [Consolidation(2, (1,))]


def test_find_duplicates_never_folds_two_user_items_or_tombstones() -> None:
    items = [
        user_item(1, "Ship the beta on Friday"),
        user_item(2, "Ship the beta on Friday"),
        item(3, text="Ship the beta on Friday", deleted=True),
    ]
    assert find_duplicates(items) == []


TEXTS = ["Ship the beta on Friday", "We ship the beta Friday", "Hire two designers", "Budget"]


@st.composite
def note_lists(draw: st.DrawFn) -> list[NoteItemView]:
    count = draw(st.integers(0, 8))
    out: list[NoteItemView] = []
    for index in range(1, count + 1):
        note = item(
            index,
            draw(st.sampled_from([NoteKind.DECISION, NoteKind.RISK])),
            draw(st.sampled_from(TEXTS)),
            locked=draw(st.booleans()),
            deleted=draw(st.booleans()),
        )
        if note.locked and draw(st.booleans()):
            note = note.model_copy(update={"origin": NoteOrigin.USER})
        out.append(note)
    return out


@given(note_lists(), st.lists(st.tuples(st.integers(0, 9), st.lists(st.integers(0, 9)))))
def test_consolidations_are_always_safe(
    items: list[NoteItemView], raw: list[tuple[int, list[int]]]
) -> None:
    by_id = {i.id: i for i in items}
    proposals = [ItemMerge(keep=f"n{k}", duplicates=[f"n{d}" for d in ds]) for k, ds in raw]
    for result in (validate_merges(proposals, items), find_duplicates(items)):
        folded = [d for c in result for d in c.duplicates]
        assert len(folded) == len(set(folded))  # nothing folded twice
        for c in result:
            keep = by_id[c.keep]
            assert not keep.deleted
            assert c.keep not in folded
            for dup_id in c.duplicates:
                dup = by_id[dup_id]
                assert dup.kind is keep.kind
                assert dup.origin is NoteOrigin.AI
                assert not dup.locked
                assert not dup.deleted
