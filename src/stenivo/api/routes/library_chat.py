"""Asking across meetings (M12): conversations and their questions."""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from stenivo.api.deps import ServicesDep
from stenivo.domain.library_chat import (
    LibraryMessageView,
    ThreadCreate,
    ThreadPatch,
    ThreadQuestion,
    ThreadSummary,
    ThreadView,
)

router = APIRouter(prefix="/api/chat/threads", tags=["library chat"])


@router.get("")
async def list_threads(services: ServicesDep) -> list[ThreadSummary]:
    return await services.library_chat.threads()


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_thread(services: ServicesDep, body: ThreadCreate) -> ThreadView:
    return await services.library_chat.create(body)


@router.get("/{thread_id}")
async def get_thread(services: ServicesDep, thread_id: str) -> ThreadView:
    return await services.library_chat.view(thread_id)


@router.patch("/{thread_id}")
async def patch_thread(services: ServicesDep, thread_id: str, body: ThreadPatch) -> ThreadSummary:
    return await services.library_chat.patch(thread_id, body)


@router.delete("/{thread_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_thread(services: ServicesDep, thread_id: str) -> Response:
    await services.library_chat.delete(thread_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{thread_id}/messages")
async def ask(
    services: ServicesDep, thread_id: str, body: ThreadQuestion
) -> list[LibraryMessageView]:
    """Answer a question across meetings; returns the saved question and answer."""
    return await services.library_chat.ask(thread_id, body.question)
