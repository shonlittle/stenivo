"""Device discovery and selection.

Devices are remembered by *name*, not index: PortAudio indices change when
hardware is plugged in or out.
"""

from __future__ import annotations

from pydantic import BaseModel

from stenivo.audio.backend import AudioBackend, RawDevice


class DeviceInfo(BaseModel):
    index: int
    name: str
    input_channels: int
    default_samplerate: float
    is_default: bool
    suggested_for_system: bool  # matches the system-audio hint (e.g. BlackHole)


class DeviceList(BaseModel):
    devices: list[DeviceInfo]
    default_mic: str | None
    suggested_system: str | None
    # "This Mac" when system audio can be recorded without BlackHole (M10).
    system_tap: str | None = None


def list_devices(backend: AudioBackend, system_hint: str, *, tap: str | None = None) -> DeviceList:
    """Input devices; ``tap`` names the no-BlackHole source when it is available."""
    raw = backend.input_devices()
    default_index = backend.default_input_index()
    hint = system_hint.strip().lower()
    devices = [
        DeviceInfo(
            index=d.index,
            name=d.name,
            input_channels=d.input_channels,
            default_samplerate=d.default_samplerate,
            is_default=d.index == default_index,
            suggested_for_system=bool(hint) and hint in d.name.lower(),
        )
        for d in raw
    ]
    default_mic = next((d.name for d in devices if d.is_default), None)
    if default_mic is not None and any(d.suggested_for_system and d.is_default for d in devices):
        # The default input is the loopback device itself; it is not a mic.
        default_mic = next((d.name for d in devices if not d.suggested_for_system), None)
    loopback = next((d.name for d in devices if d.suggested_for_system), None)
    return DeviceList(
        devices=devices,
        default_mic=default_mic,
        suggested_system=tap or loopback,  # D16: the tap first, BlackHole as fallback
        system_tap=tap,
    )


def find_device(backend: AudioBackend, name: str) -> RawDevice | None:
    """Exact name match first, then case-insensitive substring."""
    devices = backend.input_devices()
    for device in devices:
        if device.name == name:
            return device
    lowered = name.lower()
    for device in devices:
        if lowered in device.name.lower():
            return device
    return None
