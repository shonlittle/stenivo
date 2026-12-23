"""Audio input devices."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from stenivo.api.deps import ServicesDep
from stenivo.audio.backend import BackendError
from stenivo.audio.devices import DeviceList, list_devices
from stenivo.audio.sources import SourceUnavailableError
from stenivo.audio.tap import THIS_MAC, RunningAudioApp, list_audio_apps, tap_enabled

router = APIRouter(prefix="/api/devices", tags=["devices"])


class AudioAppsView(BaseModel):
    apps: list[RunningAudioApp] = []
    error: str | None = None


@router.get("/audio-apps")
async def get_audio_apps(services: ServicesDep) -> AudioAppsView:
    """Apps whose sound can be recorded alone with "This Mac" (M23)."""
    if not tap_enabled(services.env):
        return AudioAppsView()
    try:
        return AudioAppsView(apps=await asyncio.to_thread(list_audio_apps, services.env.tap_helper))
    except SourceUnavailableError as exc:
        return AudioAppsView(error=str(exc))


@router.get("")
async def get_devices(services: ServicesDep, refresh: bool = False) -> DeviceList:
    """Input devices, the default mic and the suggested system-audio device.

    ``refresh=true`` re-scans hardware so newly plugged devices appear.
    """
    hint = (await services.settings.get()).values.system_device_hint
    backend = services.audio_backend
    tap = THIS_MAC if tap_enabled(services.env) else None

    def scan() -> DeviceList:
        if refresh:
            backend.reinitialize()
        return list_devices(backend, hint, tap=tap)

    try:
        return await asyncio.to_thread(scan)
    except BackendError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
