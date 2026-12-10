"""Meeting CRUD, search, manual notes and transcript reads."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel

from stenivo.api.deps import ServicesDep
from stenivo.domain.meeting import (
    ManualNotesUpdate,
    MeetingCreate,
    MeetingDetail,
    MeetingPage,
    MeetingQuery,
    MeetingUpdate,
    Speaker,
    SpeakerMerge,
    SpeakersUpdate,
    TranscriptPage,
)
from stenivo.domain.template import Template

router = APIRouter(prefix="/api/meetings", tags=["meetings"])


class ManualNotesSaved(BaseModel):
    updated_at: datetime


@router.get("")
async def list_meetings(
    services: ServicesDep, query: Annotated[MeetingQuery, Query()]
) -> MeetingPage:
    return await services.meetings.list(query)


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_meeting(services: ServicesDep, body: MeetingCreate) -> MeetingDetail:
    default_template = (await services.settings.get()).values.default_template_id
    return await services.meetings.create(body, default_template_id=default_template)


@router.get("/{meeting_id}")
async def get_meeting(services: ServicesDep, meeting_id: str) -> MeetingDetail:
    return await services.meetings.get(meeting_id)


@router.patch("/{meeting_id}")
async def update_meeting(
    services: ServicesDep, meeting_id: str, body: MeetingUpdate
) -> MeetingDetail:
    default_template = (await services.settings.get()).values.default_template_id
    return await services.meetings.update(meeting_id, body, default_template_id=default_template)


@router.get("/{meeting_id}/template")
async def get_meeting_template(services: ServicesDep, meeting_id: str) -> Template:
    """The template this meeting's notes use (its snapshot once recording started)."""
    return await services.templates.for_meeting(meeting_id)


@router.delete("/{meeting_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_meeting(services: ServicesDep, meeting_id: str) -> Response:
    await services.meetings.delete(meeting_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/{meeting_id}/manual-notes")
async def save_manual_notes(
    services: ServicesDep, meeting_id: str, body: ManualNotesUpdate
) -> ManualNotesSaved:
    return ManualNotesSaved(
        updated_at=await services.meetings.set_manual_notes(meeting_id, body.body_md)
    )


@router.get("/{meeting_id}/transcript")
async def get_transcript(
    services: ServicesDep,
    meeting_id: str,
    after_id: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> TranscriptPage:
    return await services.meetings.transcript(meeting_id, after_id=after_id, limit=limit)


@router.get("/{meeting_id}/speakers")
async def get_speakers(services: ServicesDep, meeting_id: str) -> list[Speaker]:
    return await services.meetings.speakers(meeting_id)


@router.put("/{meeting_id}/speakers")
async def set_speakers(
    services: ServicesDep, meeting_id: str, body: SpeakersUpdate
) -> list[Speaker]:
    return await services.meetings.set_speakers(meeting_id, body.assignments)


@router.post("/{meeting_id}/speakers/merge")
async def merge_speakers(
    services: ServicesDep, meeting_id: str, body: SpeakerMerge
) -> list[Speaker]:
    return await services.meetings.merge_speakers(meeting_id, body)
