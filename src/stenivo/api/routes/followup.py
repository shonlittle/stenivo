"""Follow-up drafts (M15): read, write, save an edit, discard. Never sends."""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from stenivo.api.deps import ServicesDep
from stenivo.domain.followup import FollowupRequest, FollowupState, FollowupUpdate, FollowupView

router = APIRouter(prefix="/api/meetings/{meeting_id}/followup", tags=["followup"])


@router.get("")
async def get_followup(services: ServicesDep, meeting_id: str) -> FollowupState:
    return await services.followup.state(meeting_id)


@router.post("")
async def write_followup(
    services: ServicesDep, meeting_id: str, body: FollowupRequest
) -> FollowupView:
    """Write the draft (takes seconds). An edited draft is replaced only with ``replace``."""
    return await services.followup.generate(meeting_id, body)


@router.put("")
async def save_followup(
    services: ServicesDep, meeting_id: str, body: FollowupUpdate
) -> FollowupView:
    return await services.followup.edit(meeting_id, body)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def discard_followup(services: ServicesDep, meeting_id: str) -> Response:
    await services.followup.discard(meeting_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
