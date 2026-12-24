"""AI notes: read, refresh on demand, and user edits (which lock an item)."""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from stenivo.api.deps import ServicesDep
from stenivo.domain.enums import MeetingStatus
from stenivo.domain.notes import NoteCreate, NoteItemView, NotePatch, NotesStatus, NotesView
from stenivo.storage.errors import ConflictError

router = APIRouter(prefix="/api/meetings/{meeting_id}/notes", tags=["notes"])


@router.get("")
async def get_notes(services: ServicesDep, meeting_id: str) -> NotesView:
    await services.meetings.get(meeting_id)  # 404 for unknown meetings
    return await services.notes.view(meeting_id)


@router.post("/refresh", status_code=status.HTTP_202_ACCEPTED)
async def refresh_notes(services: ServicesDep, meeting_id: str) -> NotesStatus:
    meeting = await services.meetings.get(meeting_id)
    if meeting.status is MeetingStatus.IMPORTING:  # one pass at the end, speakers settled (D72)
        raise ConflictError("Notes are written once the recording is imported.")
    return await services.notes.refresh(meeting_id)


@router.post("", status_code=status.HTTP_201_CREATED)
async def add_note(services: ServicesDep, meeting_id: str, body: NoteCreate) -> NoteItemView:
    item = await services.notes_repo.create_user_item(meeting_id, body)
    await services.notes.publish_view(meeting_id)
    return item


@router.patch("/{note_id}")
async def edit_note(
    services: ServicesDep, meeting_id: str, note_id: int, body: NotePatch
) -> NoteItemView:
    item = await services.notes_repo.patch_item(meeting_id, note_id, body)
    await services.notes.publish_view(meeting_id)
    return item


@router.delete("/{note_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_note(services: ServicesDep, meeting_id: str, note_id: int) -> Response:
    await services.notes_repo.delete_item(meeting_id, note_id)
    await services.notes.publish_view(meeting_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
