"""Meeting chat (M11): read the history, ask a question, clear the history."""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from stenivo.api.deps import ServicesDep
from stenivo.domain.chat import ChatMessageView, ChatQuestion, ChatView

router = APIRouter(prefix="/api/meetings/{meeting_id}/chat", tags=["chat"])


@router.get("")
async def get_chat(services: ServicesDep, meeting_id: str) -> ChatView:
    await services.meetings.get(meeting_id)  # 404 for unknown meetings
    return await services.chat.view(meeting_id)


@router.post("")
async def ask(services: ServicesDep, meeting_id: str, body: ChatQuestion) -> list[ChatMessageView]:
    """Answer a question; returns the saved question and answer (takes seconds)."""
    await services.meetings.get(meeting_id)
    return await services.chat.ask(meeting_id, body.question)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def clear_chat(services: ServicesDep, meeting_id: str) -> Response:
    await services.meetings.get(meeting_id)
    await services.chat.clear(meeting_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
