"""Turn free text from the search box into a safe FTS5 query.

User input is never passed to MATCH directly: FTS5 syntax (quotes, NEAR,
column filters, ``-``) would raise errors or change meaning. Each word becomes
a quoted prefix term and all terms must match.
"""

from __future__ import annotations

import re

MAX_TERMS = 12
_WORD = re.compile(r"\w+", re.UNICODE)


def to_fts_query(text: str | None) -> str | None:
    if not text:
        return None
    words = _WORD.findall(text)[:MAX_TERMS]
    if not words:
        return None
    return " ".join(f'"{word}"*' for word in words)


#: Words too common to help find a line; left out of ``to_fts_any`` queries.
_STOPWORD_TEXT = """
a about after again all also am an and any are as at be been before being both but
by can could did do does doing done for from had has have having he her here hers
him his how i if in into is it its just me my no nor not of off on once only or
other our out over own same she should so some such than that the their them then
there these they this those through to too under until up very was we were what
when where which while who whom why will with would you your
"""
STOPWORDS = frozenset(_STOPWORD_TEXT.split())


def to_fts_any(text: str | None) -> str | None:
    """Match lines containing any of the words (stopwords dropped), ranked by bm25.

    Used by asking across meetings (M12), where a search phrase comes from the
    model and should find lines that share some of its words, not all of them.
    """
    if not text:
        return None
    words: list[str] = []
    for word in _WORD.findall(text.lower()):
        if word not in STOPWORDS and word not in words and (len(word) > 1 or word.isdigit()):
            words.append(word)
    if not words:
        return None
    return " OR ".join(f'"{word}"*' for word in words[:MAX_TERMS])
