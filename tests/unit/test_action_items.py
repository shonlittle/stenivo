"""Due groups and repeat keys for the Action items page (M14)."""

from __future__ import annotations

from datetime import date

import pytest

from stenivo.domain.action_items import DueGroup, due_group, repeat_key

THU = date(2026, 12, 10)


@pytest.mark.parametrize(
    ("due", "group"),
    [
        (None, DueGroup.NO_DATE),
        (date(2026, 12, 9), DueGroup.OVERDUE),
        (THU, DueGroup.THIS_WEEK),
        (date(2026, 12, 13), DueGroup.THIS_WEEK),  # Sunday ends the week
        (date(2026, 12, 14), DueGroup.LATER),
    ],
)
def test_due_group(due: date | None, group: DueGroup) -> None:
    assert due_group(due, THU) is group


def test_due_group_on_a_sunday() -> None:
    sunday = date(2026, 12, 13)
    assert due_group(sunday, sunday) is DueGroup.THIS_WEEK
    assert due_group(date(2026, 12, 14), sunday) is DueGroup.LATER


def test_repeat_key_ignores_case_punctuation_spacing_and_accents() -> None:
    assert repeat_key("Dana", "Send the budget.") == repeat_key(" dana", "send  the budget")
    assert repeat_key(None, "Résumé review") == repeat_key("", "resume review")
    assert repeat_key("Dana", "Send the budget") != repeat_key("Sam", "Send the budget")
    assert repeat_key(None, "预算") != repeat_key(None, "会议")  # other scripts are kept
