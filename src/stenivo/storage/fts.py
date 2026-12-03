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
