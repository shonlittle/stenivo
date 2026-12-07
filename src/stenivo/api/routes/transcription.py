"""Local speech model status and one-time download."""

from __future__ import annotations

import asyncio
import contextlib

from fastapi import APIRouter, status

from stenivo.api.deps import ServicesDep
from stenivo.transcription.base import ModelNotReadyError
from stenivo.transcription.whisper import ModelStatus

router = APIRouter(prefix="/api/transcription", tags=["transcription"])

_tasks: set[asyncio.Task[None]] = set()


async def _select_model(services: ServicesDep) -> None:
    """Follow the model size chosen in Settings."""
    services.whisper.use((await services.settings.get()).values.whisper_model)


@router.get("")
async def model_status(services: ServicesDep) -> ModelStatus:
    await _select_model(services)
    return await asyncio.to_thread(services.whisper.status)


@router.post("/prepare", status_code=status.HTTP_202_ACCEPTED)
async def prepare_model(services: ServicesDep) -> ModelStatus:
    """Download (first time only) and load the speech model in the background.

    The only call that fetches the model from the internet; poll GET for progress.
    """

    async def run() -> None:
        with contextlib.suppress(ModelNotReadyError):  # state and message are kept
            await asyncio.to_thread(services.whisper.prepare)

    await _select_model(services)
    current = await asyncio.to_thread(services.whisper.status)
    if current.state not in ("ready", "downloading", "loading"):
        task = asyncio.create_task(run())
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
        await asyncio.sleep(0)
    return await asyncio.to_thread(services.whisper.status)


@router.get("/voices")
async def voice_model_status(services: ServicesDep) -> ModelStatus:
    """The voice model that tells people apart in in-person meetings."""
    return await asyncio.to_thread(services.voices.status)


@router.post("/voices/prepare", status_code=status.HTTP_202_ACCEPTED)
async def prepare_voice_model(services: ServicesDep) -> ModelStatus:
    """Download (first time only, ~30 MB, checksum-verified) and load the voice model.

    The only call that fetches it from the internet; poll GET for progress.
    """

    async def run() -> None:
        with contextlib.suppress(ModelNotReadyError):
            await asyncio.to_thread(services.voices.prepare)

    current = await asyncio.to_thread(services.voices.status)
    if current.state not in ("ready", "downloading", "loading"):
        task = asyncio.create_task(run())
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
        await asyncio.sleep(0)
    return await asyncio.to_thread(services.voices.status)
