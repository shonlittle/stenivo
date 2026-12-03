"""Health and application metadata."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

from stenivo import __version__
from stenivo.config import Settings

router = APIRouter(prefix="/api", tags=["system"])


class Health(BaseModel):
    status: Literal["ok"] = "ok"


class ProcessingInfo(BaseModel):
    """Where meeting data is processed, so the UI can label it honestly."""

    transcription_provider: str
    transcription_is_local: bool
    llm_provider: str
    llm_is_local: bool


class AppInfo(BaseModel):
    name: str = "Stenivo"
    version: str
    processing: ProcessingInfo


@router.get("/health")
async def health() -> Health:
    """Unauthenticated liveness probe. Reveals nothing about the user."""
    return Health()


@router.get("/info")
async def info(request: Request) -> AppInfo:
    settings: Settings = request.app.state.settings
    return AppInfo(
        version=__version__,
        processing=ProcessingInfo(
            transcription_provider=settings.stt_provider,
            transcription_is_local=settings.stt_provider != "cloud",
            llm_provider=settings.llm_provider,
            llm_is_local=settings.llm_provider == "fake",
        ),
    )
