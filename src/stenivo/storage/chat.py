"""Meeting chat history (D20): stored per meeting, deleted with it, never logged."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import delete, select

from stenivo.domain.chat import ChatMessageView, ChatRole
from stenivo.storage import models as m
from stenivo.storage.db import Database


@dataclass(frozen=True)
class NewAnswer:
    text: str
    evidence: Sequence[int]
    not_in_meeting: bool
    partial: bool
    model: str


class ChatRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def messages(self, meeting_id: str, *, limit: int | None = None) -> list[ChatMessageView]:
        """Oldest first; with ``limit``, only the most recent ``limit`` messages."""
        async with self._db.session() as session:
            query = (
                select(m.ChatMessage)
                .where(m.ChatMessage.meeting_id == meeting_id)
                .order_by(m.ChatMessage.id.desc())
            )
            if limit is not None:
                query = query.limit(limit)
            rows = list(await session.scalars(query))
        return [_view(row) for row in reversed(rows)]

    async def add_exchange(
        self, meeting_id: str, question: str, answer: NewAnswer
    ) -> list[ChatMessageView]:
        """Save a question and its answer together, so a failed call leaves no orphan."""
        async with self._db.session() as session, session.begin():
            asked = m.ChatMessage(meeting_id=meeting_id, role="user", text=question)
            answered = m.ChatMessage(
                meeting_id=meeting_id,
                role="assistant",
                text=answer.text,
                evidence_json=list(answer.evidence),
                not_in_meeting=answer.not_in_meeting,
                partial=answer.partial,
                model=answer.model,
            )
            session.add_all([asked, answered])
            await session.flush()
            return [_view(asked), _view(answered)]

    async def clear(self, meeting_id: str) -> None:
        async with self._db.session() as session, session.begin():
            await session.execute(
                delete(m.ChatMessage).where(m.ChatMessage.meeting_id == meeting_id)
            )


def _view(row: m.ChatMessage) -> ChatMessageView:
    role: ChatRole = "assistant" if row.role == "assistant" else "user"
    return ChatMessageView(
        id=row.id,
        role=role,
        text=row.text,
        evidence=list(row.evidence_json or []),
        not_in_meeting=row.not_in_meeting,
        partial=row.partial,
        created_at=row.created_at,
    )
