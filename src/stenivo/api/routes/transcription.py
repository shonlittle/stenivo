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


@router.get("")
async def model_status(services: ServicesDep) -> ModelStatus:
    return await asyncio.to_thread(services.whisper.status)


@router.post("/prepare", status_code=status.HTTP_202_ACCEPTED)
async def prepare_model(services: ServicesDep) -> ModelStatus:
    """Download (first time only) and load the speech model in the background.

    The only call that fetches the model from the internet; poll GET for progress.
    """

    async def run() -> None:
        with contextlib.suppress(ModelNotReadyError):  # state and message are kept
            await asyncio.to_thread(services.whisper.prepare)

    current = await asyncio.to_thread(services.whisper.status)
    if current.state not in ("ready", "downloading", "loading"):
        task = asyncio.create_task(run())
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
        await asyncio.sleep(0)
    return await asyncio.to_thread(services.whisper.status)
