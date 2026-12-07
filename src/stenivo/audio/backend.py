"""Thin seam over PortAudio (via sounddevice) so everything above it is testable.

sounddevice is imported lazily: the rest of the app (and CI without audio
hardware) works without loading PortAudio until a device is actually used.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np
import numpy.typing as npt

logger = logging.getLogger(__name__)

#: ``(block, status)``; block is float32 of shape (frames, channels).
StreamCallback = Callable[[npt.NDArray[np.float32], str | None], None]


class BackendError(RuntimeError):
    """A device could not be listed, opened or started."""


@dataclass(frozen=True)
class RawDevice:
    index: int
    name: str
    input_channels: int
    default_samplerate: float


class InputStream(Protocol):
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def close(self) -> None: ...


class AudioBackend(Protocol):
    def input_devices(self) -> list[RawDevice]: ...
    def default_input_index(self) -> int | None: ...
    def open_input(
        self,
        device_index: int,
        *,
        channels: int,
        samplerate: int,
        blocksize: int,
        callback: StreamCallback,
    ) -> InputStream: ...
    def reinitialize(self) -> None:
        """Re-scan hardware (PortAudio only sees hot-plugged devices after this)."""
        ...


class SoundDeviceBackend:
    """Production backend. PortAudio calls are serialized by a lock."""

    def __init__(self) -> None:
        self._lock = threading.RLock()

    @staticmethod
    def _sd() -> Any:
        # Lazy: importing sounddevice loads the PortAudio library.
        try:
            import sounddevice  # pyright: ignore[reportMissingTypeStubs]
        except OSError as exc:  # PortAudio library missing
            raise BackendError("PortAudio is not available on this system") from exc
        return sounddevice

    def input_devices(self) -> list[RawDevice]:
        with self._lock:
            try:
                devices = self._sd().query_devices()
            except Exception as exc:
                raise BackendError(f"Could not list audio devices: {exc}") from exc
        return [
            RawDevice(
                index=i,
                name=str(d["name"]),
                input_channels=int(d["max_input_channels"]),
                default_samplerate=float(d["default_samplerate"]),
            )
            for i, d in enumerate(devices)
            if int(d["max_input_channels"]) > 0
        ]

    def default_input_index(self) -> int | None:
        with self._lock:
            try:
                index = self._sd().default.device[0]
            except Exception:
                return None
        return int(index) if index is not None and int(index) >= 0 else None

    def open_input(
        self,
        device_index: int,
        *,
        channels: int,
        samplerate: int,
        blocksize: int,
        callback: StreamCallback,
    ) -> InputStream:
        sd = self._sd()

        def _callback(indata: Any, _frames: int, _time: Any, status: Any) -> None:
            callback(indata, str(status) if status else None)

        with self._lock:
            try:
                stream = sd.InputStream(
                    device=device_index,
                    channels=channels,
                    samplerate=samplerate,
                    blocksize=blocksize,
                    dtype="float32",
                    callback=_callback,
                )
            except Exception as exc:
                raise BackendError(
                    f"Could not open the audio device. Check it is connected and try again. ({exc})"
                ) from exc
        return _LockedStream(stream, self._lock)

    def reinitialize(self) -> None:
        sd = self._sd()
        with self._lock:
            # sounddevice has no public API for a hardware re-scan.
            sd._terminate()  # pyright: ignore[reportPrivateUsage]
            sd._initialize()  # pyright: ignore[reportPrivateUsage]


class _LockedStream:
    def __init__(self, stream: Any, lock: threading.RLock) -> None:
        self._stream = stream
        self._lock = lock

    def start(self) -> None:
        with self._lock:
            try:
                self._stream.start()
            except Exception as exc:
                raise BackendError(
                    "Could not start the audio device. Check it is connected and try again. "
                    f"({exc})"
                ) from exc

    def stop(self) -> None:
        with self._lock:
            try:
                self._stream.stop()
            except Exception:  # device may already be gone
                logger.debug("Ignoring error while stopping stream", exc_info=True)

    def close(self) -> None:
        with self._lock:
            try:
                self._stream.close()
            except Exception:
                logger.debug("Ignoring error while closing stream", exc_info=True)
