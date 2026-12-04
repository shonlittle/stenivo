"""Merge and dedupe: example cases plus property tests."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from stenivo.domain.enums import NoteKind
from stenivo.notes.merge import apply_plan, normalise, plan_merge, similar
from stenivo.notes.validate import CleanDelta, NewNote, NoteChange
from tests.notes_helpers import item


def new(text: str, kind: NoteKind = NoteKind.DECISION, ev: tuple[int, ...] = (5,)) -> NewNote:
    return NewNote(kind=kind, text=text, evidence=ev)


def test_normalise_and_similarity() -> None:
    assert normalise("We'll ship THE beta, on Friday!") == "ship beta friday"
    assert similar("Ship the beta on Friday", "We ship beta on friday.")
    assert not similar("Ship the beta on Friday", "Delay the beta to Monday")
    assert not similar("Budget", "Budget review with finance next quarter")


def test_duplicate_add_merges_evidence_into_existing_item() -> None:
    items = [item(1, text="Ship the beta on Friday", evidence=[1])]
    plan = plan_merge(CleanDelta("s", adds=[new("We will ship the beta on Friday")]), items)
    assert plan.creates == []
    assert plan.changes == [NoteChange(id=1, add_evidence=(5,))]
    assert plan.merged == 1


def test_same_text_different_kind_is_not_a_duplicate() -> None:
    items = [item(1, NoteKind.DECISION, "Ship the beta on Friday")]
    plan = plan_merge(CleanDelta("s", adds=[new("Ship the beta on Friday", NoteKind.RISK)]), items)
    assert len(plan.creates) == 1


def test_locked_and_deleted_items_block_changes_and_resurrection() -> None:
    items = [
        item(1, text="Ship the beta on Friday", locked=True),
        item(2, text="Hire a designer", deleted=True),
    ]
    plan = plan_merge(
        CleanDelta(
            "s",
            adds=[new("Ship the beta on Friday"), new("Hire a designer")],
            changes=[NoteChange(id=1, text="x", add_evidence=(5,))],
        ),
        items,
    )
    assert plan.empty
    assert plan.blocked == 3


def test_adds_in_one_delta_dedupe_against_each_other() -> None:
    plan = plan_merge(
        CleanDelta(
            "s",
            adds=[
                new("Ship the beta on Friday", ev=(5,)),
                new("ship beta friday", ev=(6,)),
            ],
        ),
        [],
    )
    assert [(c.text, c.evidence) for c in plan.creates] == [("Ship the beta on Friday", (5, 6))]


def test_owner_filled_but_never_overwritten() -> None:
    items = [
        item(1, NoteKind.ACTION_ITEM, "Send the contract", owner=None),
        item(2, NoteKind.ACTION_ITEM, "Update pricing page", owner="Dana"),
    ]
    adds = [
        NewNote(NoteKind.ACTION_ITEM, "Send the contract", (5,), owner="Me"),
        NewNote(NoteKind.ACTION_ITEM, "Update the pricing page", (6,), owner="Sam"),
    ]
    plan = plan_merge(CleanDelta("s", adds=adds), items)
    by_id = {c.id: c for c in plan.changes}
    assert by_id[1].owner == "Me"
    assert by_id[2].owner is None


def test_no_op_changes_are_dropped() -> None:
    items = [item(1, text="Ship it", evidence=[5])]
    plan = plan_merge(CleanDelta("s", changes=[NoteChange(id=1, add_evidence=(5,))]), items)
    assert plan.empty


# ----------------------------------------------------------- properties

WORDS = st.sampled_from(
    [
        "ship",
        "beta",
        "friday",
        "pricing",
        "contract",
        "budget",
        "hire",
        "designer",
        "review",
        "logs",
        "api",
        "launch",
        "region",
        "eu",
        "customers",
        "risk",
        "delay",
        "migrate",
        "database",
    ]
)
TEXTS = st.lists(WORDS, min_size=1, max_size=7).map(" ".join)
KINDS = st.sampled_from(list(NoteKind))
NEW_NOTES = st.builds(
    NewNote,
    kind=KINDS,
    text=TEXTS,
    evidence=st.lists(st.integers(1, 50), min_size=1, max_size=3).map(tuple),
)


@settings(max_examples=150, deadline=None)
@given(adds=st.lists(NEW_NOTES, max_size=12))
def test_merging_the_same_delta_twice_adds_nothing_new(adds: list[NewNote]) -> None:
    delta = CleanDelta("s", adds=adds)
    first = plan_merge(delta, [])
    state = apply_plan([], first, next_id=1)
    second = plan_merge(delta, state)
    assert second.creates == []
    assert all(not c.text and not c.owner and not c.add_evidence for c in second.changes)


@settings(max_examples=150, deadline=None)
@given(adds=st.lists(NEW_NOTES, max_size=12))
def test_no_two_notes_of_a_kind_are_similar(adds: list[NewNote]) -> None:
    state = apply_plan([], plan_merge(CleanDelta("s", adds=adds), []), next_id=1)
    for i, a in enumerate(state):
        for b in state[i + 1 :]:
            assert (
                a.kind is not b.kind or not similar(a.text, b.text) or not similar(b.text, a.text)
            )
    assert all(n.evidence for n in state)


@settings(max_examples=150, deadline=None)
@given(adds=st.lists(NEW_NOTES, max_size=12), locked_text=TEXTS, kind=KINDS)
def test_locked_items_never_change(adds: list[NewNote], locked_text: str, kind: NoteKind) -> None:
    locked = item(1, kind, locked_text, locked=True, evidence=[1])
    changes = [NoteChange(id=1, text="rewritten", add_evidence=(9,))]
    plan = plan_merge(CleanDelta("s", adds=adds, changes=changes), [locked])
    assert all(c.id != 1 for c in plan.changes)
    state = apply_plan([locked], plan, next_id=2)
    assert state[0] == locked
