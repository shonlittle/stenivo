"""Fan-out of live events to WebSocket clients.

Every event gets a monotonic ``seq``. A client that falls behind loses only
level-meter updates; if anything else would be dropped, the subscription is
marked stale and the socket closes, so the client reconnects and resyncs
from REST instead of silently missing transcript lines.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any

Payload = dict[str, Any]

QUEUE_SIZE = 500
DROPPABLE = frozenset({"audio.level"})


class Subscription:
    def __init__(self, meeting_id: str) -> None:
        self.meeting_id = meeting_id
        self.queue: asyncio.Queue[Payload] = asyncio.Queue(QUEUE_SIZE)
        self.stale = False

    def offer(self, payload: Payload) -> None:
        if self.stale:
            return
        try:
            self.queue.put_nowait(payload)
        except asyncio.QueueFull:
            if payload.get("type") not in DROPPABLE:
                self.stale = True
                # Wake the reader so it notices and closes.
                with_space = self.queue.get_nowait()
                del with_space
                self.queue.put_nowait({"type": "resync"})


class EventHub:
    def __init__(self) -> None:
        self._seq = 0
        self._subs: defaultdict[str, set[Subscription]] = defaultdict(set)

    @property
    def seq(self) -> int:
        return self._seq

    def publish(self, meeting_id: str, payload: Payload) -> int:
        """Must be called on the event loop thread."""
        self._seq += 1
        event = {**payload, "seq": self._seq, "meeting_id": meeting_id}
        for sub in tuple(self._subs.get(meeting_id, ())):
            sub.offer(event)
        return self._seq

    def subscribe(self, meeting_id: str) -> Subscription:
        sub = Subscription(meeting_id)
        self._subs[meeting_id].add(sub)
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        subs = self._subs.get(sub.meeting_id)
        if subs is not None:
            subs.discard(sub)
            if not subs:
                del self._subs[sub.meeting_id]

    def subscriber_count(self, meeting_id: str) -> int:
        return len(self._subs.get(meeting_id, ()))
