"""Importing a recording: send a file, make a meeting from it, follow or cancel it (M24)."""

from __future__ import annotations

from typing import Annotated
from urllib.parse import unquote

from fastapi import APIRouter, Header, Request, Response, status

from stenivo.api.deps import ServicesDep
from stenivo.domain.imports import ActiveImport, ImportRequest, UploadedFile
from stenivo.domain.meeting import MeetingDetail

router = APIRouter(prefix="/api", tags=["imports"])


@router.post("/imports/file", status_code=status.HTTP_201_CREATED)
async def upload(
    services: ServicesDep,
    request: Request,
    x_file_name: Annotated[str, Header(max_length=2000)],
    content_length: Annotated[int | None, Header()] = None,
) -> UploadedFile:
    """The file is the raw request body. Its (percent-encoded) name comes in a
    header rather than the URL, which would end up in access logs."""
    return await services.imports.receive(unquote(x_file_name), request.stream(), content_length)


@router.delete("/imports/file/{upload_id}", status_code=status.HTTP_204_NO_CONTENT)
async def discard(services: ServicesDep, upload_id: str) -> Response:
    services.imports.discard_upload(upload_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/imports")
async def active(services: ServicesDep) -> ActiveImport | None:
    """The import under way, if any."""
    return services.imports.active()


@router.post("/imports", status_code=status.HTTP_201_CREATED)
async def create(services: ServicesDep, body: ImportRequest) -> MeetingDetail:
    return await services.imports.create(body)


@router.delete("/meetings/{meeting_id}/import", status_code=status.HTTP_204_NO_CONTENT)
async def cancel(services: ServicesDep, meeting_id: str) -> Response:
    """Stop importing; the meeting and Stenivo's copy of the file are deleted."""
    await services.imports.cancel(meeting_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/meetings/{meeting_id}/import/retry", status_code=status.HTTP_204_NO_CONTENT)
async def retry(services: ServicesDep, meeting_id: str) -> Response:
    await services.imports.retry(meeting_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
