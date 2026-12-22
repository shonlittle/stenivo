"""The validator stops unsupported notes and invented owners or due dates."""

from __future__ import annotations

from stenivo.domain.enums import ActionStatus, NoteKind
from stenivo.notes.schemas import ItemResolution, ItemUpdate, NewItem, NotesDelta
from stenivo.notes.validate import is_stated, validate_delta
from tests.notes_helpers import item, segs

WINDOW = segs(
    (10, "Others", "Dana will update the pricing page by Friday."),
    (11, "Me", "I'll send the contract tomorrow."),
    (12, "Others", "Someone should look at the logs."),
)


def delta(**kw: object) -> NotesDelta:
    return NotesDelta.model_validate({"rolling_summary": "s", **kw})


def test_items_need_evidence_from_the_window() -> None:
    clean = validate_delta(
        delta(
            add=[
                NewItem(kind=NoteKind.DECISION, text="Use plan B", evidence=[999]),
                NewItem(kind=NoteKind.DECISION, text="Use plan A", evidence=[10, 999, 10]),
                NewItem(kind=NoteKind.RISK, text="   ", evidence=[10]),
            ]
        ),
        [],
        WINDOW,
    )
    assert [(a.text, a.evidence) for a in clean.adds] == [("Use plan A", (10,))]
    assert clean.dropped == 2


def test_owner_and_due_kept_only_when_stated() -> None:
    clean = validate_delta(
        delta(
            add=[
                NewItem(
                    kind=NoteKind.ACTION_ITEM,
                    text="Update pricing page",
                    owner="Dana",
                    due_text="by Friday",
                    evidence=[10],
                ),
                NewItem(
                    kind=NoteKind.ACTION_ITEM,
                    text="Look at the logs",
                    owner="Sam",  # nobody said Sam
                    due_text="next week",  # nobody said when
                    evidence=[12],
                ),
                NewItem(kind=NoteKind.ACTION_ITEM, text="Send contract", owner="Me", evidence=[11]),
                NewItem(kind=NoteKind.DECISION, text="Pricing", owner="Dana", evidence=[10]),
            ]
        ),
        [],
        WINDOW,
    )
    got = [(a.text, a.owner, a.due_text) for a in clean.adds]
    assert got == [
        ("Update pricing page", "Dana", "by Friday"),
        ("Look at the logs", None, None),
        ("Send contract", "Me", None),  # "I'll ..." by the Me speaker
        ("Pricing", None, None),  # only action items carry owners
    ]


def test_is_stated_matches_whole_words_only() -> None:
    window = segs((1, "Others", "Danielle owns it"))
    assert not is_stated("Dan", window.values())
    assert is_stated("danielle", window.values())
    assert not is_stated("Others", window.values())  # no first-person commitment


def test_updates_and_resolutions_must_target_open_unlocked_items() -> None:
    items = [
        item(1, NoteKind.ACTION_ITEM, "Send contract"),
        item(2, NoteKind.OPEN_QUESTION, "Which region?"),
        item(3, NoteKind.DECISION, "Locked one", locked=True),
        item(4, NoteKind.DECISION, "Gone", deleted=True),
    ]
    clean = validate_delta(
        delta(
            update=[
                ItemUpdate(id="n1", status="done", evidence=[11]),
                ItemUpdate(id="n3", text="changed", evidence=[11]),
                ItemUpdate(id="n4", text="changed", evidence=[11]),
                ItemUpdate(id="n77", text="unknown", evidence=[11]),
                ItemUpdate(id="D1", text="bad ref", evidence=[11]),
                ItemUpdate(id="n1", text="no evidence", evidence=[]),
            ],
            resolve=[
                ItemResolution(id="n2", resolution="EU first", evidence=[10]),
                ItemResolution(id="n1", resolution="actions can't be resolved", evidence=[10]),
            ],
        ),
        items,
        WINDOW,
    )
    assert [(c.id, c.status, c.resolution) for c in clean.changes] == [
        (1, ActionStatus.DONE, None),
        (2, None, "EU first"),
    ]
    assert clean.dropped == 6


def test_segment_tags_copied_into_text_are_removed() -> None:
    new = NewItem(
        kind=NoteKind.DECISION, text="Ship it [seg:1] on Friday. [seg:1 00:00:10 Me]", evidence=[1]
    )
    clean = validate_delta(
        delta(rolling_summary="They will ship. [seg:1]", add=[new]), [], segs((1, "Me", "Ship it."))
    )
    assert clean.adds[0].text == "Ship it on Friday."
    assert clean.rolling_summary == "They will ship."
