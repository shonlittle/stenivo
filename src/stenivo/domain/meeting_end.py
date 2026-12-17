"""Has the meeting ended? A rule over the transcript (M17, D46).

Pure: the session controller feeds it the final transcript lines (already
past the transcript filter, so Whisper's "Thank you." on silence never gets
here) and asks it, on a timer, whether to ask the user. Times are meeting
seconds from ``MeetingClock``, so a paused stretch never counts as silence.

Two ways to fire:

* ``farewell``: a goodbye within the last ``farewell_window_s`` of speech,
  then ``farewell_silence_s`` with nobody speaking;
* ``silence``: nobody has said anything for ``silence_s``.

After it fires (and after *Keep recording*) it stays quiet until someone
speaks again, so one long silence asks once.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

EndReason = Literal["silence", "farewell"]

SILENCE_SECONDS = 600.0
FAREWELL_SILENCE_SECONDS = 60.0
FAREWELL_WINDOW_SECONDS = 30.0
COUNTDOWN_SECONDS = 120.0

_FAREWELLS = (
    r"bye",
    r"bye bye",
    r"good ?bye",
    r"see (you|ya)",
    r"talk (to you )?(soon|later)",
    r"speak (to you )?(soon|later)",
    r"catch you later",
    r"take care",
    r"until next time",
    r"have a (good|great|nice) (one|day|evening|night|weekend|rest of (your|the) (day|week))",
    r"(thanks|thank you|cheers) (everyone|everybody|all|guys|folks)",
)
_FAREWELL = re.compile(r"\b(" + "|".join(_FAREWELLS) + r")\b")


def _normal(text: str) -> str:
    """Lower case, accents and punctuation removed, single spaces."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    words = re.sub(r"[^a-z0-9' ]+", " ", plain.replace("\u2019", "'"))
    return " ".join(words.replace("'", "").split())


def is_farewell(text: str) -> bool:
    """A goodbye said as whole words ("Thanks everyone, bye!"), English only."""
    return _FAREWELL.search(_normal(text)) is not None


@dataclass
class EndWatch:
    """Watches one recording; ``start`` is the meeting time it began watching."""

    start: float
    silence_s: float = SILENCE_SECONDS
    farewell_silence_s: float = FAREWELL_SILENCE_SECONDS
    farewell_window_s: float = FAREWELL_WINDOW_SECONDS

    def __post_init__(self) -> None:
        self.last_speech: float = self.start
        self.spoke: bool = False
        self.farewell_at: float | None = None
        self.armed: bool = True

    def heard(self, text: str, at: float) -> None:
        """A final transcript line that ended at meeting time ``at``."""
        if not text.strip():
            return
        self.last_speech = max(self.last_speech, at)
        self.spoke = True
        if is_farewell(text):
            self.farewell_at = at
        self.armed = True

    def disarm(self) -> None:
        """Asked (or told to keep going): wait for new speech before asking again."""
        self.armed = False

    def check(self, now: float) -> EndReason | None:
        if not self.armed:
            return None
        quiet = now - self.last_speech
        if (
            self.farewell_at is not None
            and self.last_speech - self.farewell_at <= self.farewell_window_s
            and quiet >= self.farewell_silence_s
        ):
            return "farewell"
        if quiet >= self.silence_s:
            return "silence"
        return None
