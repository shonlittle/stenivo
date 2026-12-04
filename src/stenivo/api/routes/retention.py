"""Retention status, a preview of what new settings would delete, and a manual run."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from stenivo.api.deps import ServicesDep
from stenivo.storage.retention import RetentionPreview, RetentionStatus

router = APIRouter(prefix="/api/retention", tags=["retention"])

Days = Annotated[int | None, Query(ge=1, le=36500)]


@router.get("")
async def retention_status(services: ServicesDep) -> RetentionStatus:
    return services.retention.status()


@router.get("/preview")
async def retention_preview(
    services: ServicesDep,
    audio_retention_days: Days = None,
    meeting_retention_days: Days = None,
) -> RetentionPreview:
    """Counts only (no deletion) — shown before the user saves shorter retention."""
    return await services.retention.preview(
        audio_retention_days=audio_retention_days,
        meeting_retention_days=meeting_retention_days,
    )


@router.post("/run")
async def run_retention(services: ServicesDep) -> RetentionStatus:
    await services.retention.run()
    return services.retention.status()
