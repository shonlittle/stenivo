"""When to run the next incremental notes pass.

Pure state machine driven by an injected clock, so tests use a fake clock.
A pass is due when enough time has passed *and* enough new words arrived,
when words have waited too long (short meetings), or when the user asks.
At most one pass runs at a time; triggers during a pass coalesce into one
follow-up pass. Failures back off exponentially.
"""

from __future__ import annotations

from dataclasses import dataclass

MAX_WAIT_FACTOR = 3  # run with fewer words once they've waited 3 intervals
BACKOFF_START = 15.0
BACKOFF_MAX = 300.0
NOT_RETRYABLE_BACKOFF = 60.0  # e.g. missing key: check again now and then


@dataclass
class NotesTrigger:
    interval: float
    min_words: int
    last_run_at: float
    pending_words: int = 0
    refresh_requested: bool = False
    in_flight: bool = False
    failures: int = 0
    not_before: float = 0.0

    def add_words(self, words: int) -> None:
        self.pending_words += max(0, words)

    def request_refresh(self) -> None:
        self.refresh_requested = True

    def due(self, now: float) -> bool:
        if self.in_flight:
            return False
        if self.refresh_requested:
            return True
        if self.pending_words <= 0 or now < self.not_before:
            return False
        waited = now - self.last_run_at
        if waited >= self.interval and self.pending_words >= self.min_words:
            return True
        return waited >= self.interval * MAX_WAIT_FACTOR

    def begin(self) -> int:
        """Start a pass; returns the words it covers (restored on failure)."""
        self.in_flight = True
        self.refresh_requested = False
        words, self.pending_words = self.pending_words, 0
        return words

    def succeeded(self, now: float, *, has_more: bool) -> None:
        self.in_flight = False
        self.failures = 0
        self.not_before = 0.0
        self.last_run_at = now
        if has_more:  # the window was capped; continue right away
            self.refresh_requested = True

    def failed(self, now: float, words: int, *, retryable: bool) -> float:
        """Record a failure; returns seconds until the next automatic try."""
        self.in_flight = False
        self.pending_words += words
        self.failures += 1
        self.refresh_requested = False
        delay = (
            min(BACKOFF_START * 2 ** (self.failures - 1), BACKOFF_MAX)
            if retryable
            else NOT_RETRYABLE_BACKOFF
        )
        self.not_before = now + delay
        # Retry as soon as the backoff ends, regardless of the word threshold.
        self.last_run_at = now + delay - self.interval * MAX_WAIT_FACTOR
        return delay
