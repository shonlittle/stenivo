"""Helpers for tests that stop a meeting: post-meeting processing runs in the background."""

from __future__ import annotations

import time
from typing import Any

from fastapi.testclient import TestClient

DONE = frozenset({"completed", "needs_attention"})


def wait_until_done(api: TestClient, meeting_id: str, limit_s: float = 15.0) -> dict[str, Any]:
    """Poll the session until finalizing is over; returns the last snapshot."""
    deadline = time.monotonic() + limit_s
    while True:
        snapshot: dict[str, Any] = api.get(f"/api/meetings/{meeting_id}/session").json()
        if snapshot["status"] in DONE:
            return snapshot
        if time.monotonic() > deadline:
            raise AssertionError(f"meeting still {snapshot['status']}")
        time.sleep(0.05)
