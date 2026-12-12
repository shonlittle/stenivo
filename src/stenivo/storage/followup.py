"""Follow-up drafts (M15, D36): one per meeting, deleted with it, never logged."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from stenivo.domain.followup import FollowupView
from stenivo.storage import models as m
from stenivo.storage.db import Database
from stenivo.storage.errors import NotFoundError


@dataclass(frozen=True)
class NewDraft:
    subject: str
    body: str
    instruction: str | None
    unknown_names: Sequence[str]
    model: str
    prompt_version: str


class FollowupRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def get(self, meeting_id: str) -> FollowupView | None:
        async with self._db.session() as session:
            row = await session.get(m.FollowupDraft, meeting_id)
            return _view(row) if row else None

    async def put(self, meeting_id: str, draft: NewDraft) -> FollowupView:
        """Save a freshly written draft, replacing any earlier one."""
        async with self._db.session() as session, session.begin():
            row = await session.get(m.FollowupDraft, meeting_id)
            if row is None:
                row = m.FollowupDraft(meeting_id=meeting_id)
                session.add(row)
            row.subject = draft.subject
            row.body = draft.body
            row.instruction = draft.instruction
            row.edited = False
            row.unknown_names_json = list(draft.unknown_names)
            row.model = draft.model
            row.prompt_version = draft.prompt_version
            row.created_at = m.utcnow()
            row.updated_at = row.created_at
        return await self._required(meeting_id)

    async def edit(self, meeting_id: str, *, subject: str, body: str) -> FollowupView:
        async with self._db.session() as session, session.begin():
            row = await session.get(m.FollowupDraft, meeting_id)
            if row is None:
                raise NotFoundError("There is no follow-up draft to save; write one first.")
            row.subject = subject
            row.body = body
            row.edited = True
        return await self._required(meeting_id)

    async def delete(self, meeting_id: str) -> None:
        async with self._db.session() as session, session.begin():
            row = await session.get(m.FollowupDraft, meeting_id)
            if row is not None:
                await session.delete(row)

    async def _required(self, meeting_id: str) -> FollowupView:
        view = await self.get(meeting_id)
        if view is None:  # pragma: no cover - written just before
            raise NotFoundError("Follow-up draft not found")
        return view


def _view(row: m.FollowupDraft) -> FollowupView:
    return FollowupView(
        subject=row.subject,
        body=row.body,
        instruction=row.instruction,
        edited=row.edited,
        unknown_names=list(row.unknown_names_json or []),
        model=row.model,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
