"""Health and application metadata."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from stenivo import __version__
from stenivo.api.deps import ServicesDep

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
async def info(services: ServicesDep) -> AppInfo:
    """Providers the next meeting will use (Settings, or the environment if locked)."""
    user = (await services.settings.get()).values
    return AppInfo(
        version=__version__,
        processing=ProcessingInfo(
            transcription_provider=user.stt_provider,
            transcription_is_local=user.stt_provider != "cloud",
            llm_provider=user.llm_provider,
            llm_is_local=user.llm_provider in ("fake", "ollama"),
        ),
    )
