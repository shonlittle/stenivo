"""Prep briefs (M16): related meetings, lists and the written brief."""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from stenivo.api.deps import ServicesDep
from stenivo.domain.prep import PrepState, RelatedExclusion

router = APIRouter(prefix="/api/meetings/{meeting_id}/prep", tags=["prep"])


@router.get("")
async def get_prep(services: ServicesDep, meeting_id: str) -> PrepState:
    return await services.prep.state(meeting_id)


@router.post("")
async def write_prep(services: ServicesDep, meeting_id: str) -> PrepState:
    """Write (or rewrite) the brief from the included related meetings (takes seconds)."""
    return await services.prep.generate(meeting_id)


@router.patch("/related")
async def exclude_related(
    services: ServicesDep, meeting_id: str, body: RelatedExclusion
) -> PrepState:
    """Leave a related meeting out of the brief, or bring it back."""
    return await services.prep.exclude(meeting_id, body)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def discard_prep(services: ServicesDep, meeting_id: str) -> Response:
    await services.prep.discard(meeting_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
