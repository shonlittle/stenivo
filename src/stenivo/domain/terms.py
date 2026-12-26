"""Names and terms the speech model should know how to spell (M25).

The words are hints for the local speech model only (D75): they are never
logged, never sent to the AI provider, and nothing is replaced afterwards.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterable, Sequence

MAX_TERMS = 40
MAX_TERM_CHARS = 60


def clean_terms(values: Iterable[str]) -> list[str]:
    """One tidy line per term; empty ones and repeats (ignoring case) are dropped."""
    kept: dict[str, str] = {}
    for value in values:
        printable = "".join(
            " " if unicodedata.category(c).startswith("C") else c
            for c in unicodedata.normalize("NFC", value)
        )
        term = " ".join(printable.split())
        if term:
            kept.setdefault(term.casefold(), term)
    return list(kept.values())


def checked_terms(values: list[str]) -> list[str]:
    """The Settings list, cleaned; raises when it is over the limits."""
    terms = clean_terms(values)
    if len(terms) > MAX_TERMS:
        raise ValueError(f"The list can have at most {MAX_TERMS} names and terms")
    if any(len(term) > MAX_TERM_CHARS for term in terms):
        raise ValueError(f"A name or term can have at most {MAX_TERM_CHARS} characters")
    return terms


def meeting_terms(participants: Iterable[str], listed: Iterable[str]) -> list[str]:
    """The people in this meeting first, then the list from Settings (D74).

    Calendar guests without a name are shown by email address, which nobody
    says out loud, so those are left out.
    """
    people = (name for name in participants if "@" not in name and len(name) <= MAX_TERM_CHARS)
    return clean_terms([*people, *listed])


def join_terms(terms: Sequence[str]) -> str:
    return ", ".join(terms)


def fit_terms(terms: Sequence[str], size: Callable[[str], int], room: int) -> list[str]:
    """The terms that fit in ``room``, earlier ones first.

    ``size`` measures the joined text, because the model counts tokens, not
    words. A long term that doesn't fit doesn't keep shorter ones out.
    """
    kept: list[str] = []
    for term in terms:
        if size(join_terms([*kept, term])) <= room:
            kept.append(term)
    return kept
