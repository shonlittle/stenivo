"""Meeting exports: Markdown, plain text and JSON (clipboard copy is client-side)."""

from __future__ import annotations

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response

from stenivo.api.deps import ServicesDep
from stenivo.export.build import build_export
from stenivo.export.render import export_filename, to_markdown, to_text

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/meetings/{meeting_id}", tags=["export"])

ExportFormat = Literal["md", "txt", "json"]
MEDIA_TYPES: dict[ExportFormat, str] = {
    "md": "text/markdown; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
    "json": "application/json",
}


@router.get("/export")
async def export_meeting(
    services: ServicesDep,
    meeting_id: str,
    format: Annotated[ExportFormat, Query()] = "md",
    summary_only: Annotated[bool, Query(description="Leave out my notes and transcript")] = False,
) -> Response:
    export = await build_export(
        meeting_id,
        meetings=services.meetings,
        notes=services.notes_repo,
        templates=services.templates,
    )
    if format == "json":
        body = export.model_dump_json(indent=2) + "\n"
    elif format == "md":
        body = to_markdown(export, summary_only=summary_only)
    else:
        body = to_text(export, summary_only=summary_only)
    data = body.encode()
    logger.info(
        "Meeting exported",
        extra={"meeting_id": meeting_id, "format": format, "bytes": len(data)},
    )
    filename = export_filename(export, format)
    return Response(
        content=data,
        media_type=MEDIA_TYPES[format],
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )
