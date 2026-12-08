"""System audio without BlackHole: the ``stenivo-tap`` helper (M10, D14 to D16).

The Swift helper in ``native/stenivo-tap`` captures everything this Mac plays
(except Stenivo) with a Core Audio process tap and writes 16 kHz mono float32
to stdout; status lines (JSON) go to stderr. ``TapHelperSource`` runs it as a
child process and turns its output into the same chunks a ``DeviceSource``
gives, so pipelines, segmenter and watchdogs don't know the difference.

macOS asks once for "System Audio Recording" permission for the app that
started Stenivo. When it is off, macOS sends exact silence rather than an
error; the helper reports that as ``silent_while_playing`` when another app
is playing sound, which becomes a warning here.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import platform
import queue
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import IO

import numpy as np
import numpy.typing as npt

from stenivo.audio.sources import SourceUnavailableError
from stenivo.audio.types import SAMPLE_RATE, Chunk
from stenivo.config import Settings
from stenivo.domain.enums import AudioSource

logger = logging.getLogger(__name__)

#: The name of the tap in device choices and settings.
THIS_MAC = "This Mac"
MIN_MACOS = (14, 4)
CHUNK_SECONDS = 0.064
READY_TIMEOUT_SECONDS = 5.0

PERMISSION_HELP = (
    "Stenivo hears only silence from this Mac while another app plays sound. Allow "
    "Stenivo in System Settings > Privacy & Security > Screen & System Audio "
    "Recording (System Audio Recording Only), then stop and start the recording."
)
START_HELP = "Try again, or choose BlackHole under System audio (see README > System audio)."
ROUTING_HELP = (
    "Check that the meeting app plays through this Mac (not a phone or another "
    "device) and is not muted. If Stenivo was never allowed, see System Settings > "
    "Privacy & Security > Screen & System Audio Recording."
)


def macos_supports_tap(release: str | None = None) -> bool:
    """macOS 14.4 or later (the process-tap API)."""
    release = platform.mac_ver()[0] if release is None else release
    if not release:
        return False
    parts = [int(p) for p in release.split(".")[:2] if p.isdigit()]
    return tuple(parts + [0] * (2 - len(parts))) >= MIN_MACOS


def tap_available(helper: Path | None, *, release: str | None = None) -> bool:
    return helper is not None and os.access(helper, os.X_OK) and macos_supports_tap(release)


def tap_enabled(settings: Settings) -> bool:
    """Whether "This Mac" can be offered as the system-audio source."""
    return (
        settings.system_audio_tap
        and settings.audio_backend == "device"
        and tap_available(settings.tap_helper)
    )


Spawn = Callable[[Sequence[str]], "subprocess.Popen[bytes]"]


def _spawn(argv: Sequence[str]) -> subprocess.Popen[bytes]:
    return subprocess.Popen(  # noqa: S603 - our own helper, fixed arguments
        list(argv),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
        close_fds=True,
    )


class TapHelperSource:
    """System audio from the ``stenivo-tap`` helper process."""

    def __init__(
        self,
        helper: Path,
        kind: AudioSource = AudioSource.SYSTEM,
        *,
        queue_seconds: float = 30.0,
        exclude_pids: Sequence[int] | None = None,
        spawn: Spawn = _spawn,
        time_fn: Callable[[], float] = time.monotonic,
        ready_timeout: float = READY_TIMEOUT_SECONDS,
    ) -> None:
        self.kind = kind
        self.routing_help = ROUTING_HELP
        self.permission_help = PERMISSION_HELP
        self._helper = helper
        self._exclude = list(exclude_pids) if exclude_pids is not None else [os.getpid()]
        self._spawn = spawn
        self._time = time_fn
        self._ready_timeout = ready_timeout
        self._chunk_bytes = round(SAMPLE_RATE * CHUNK_SECONDS) * 4
        max_chunks = max(4, int(queue_seconds / CHUNK_SECONDS))
        self._queue: queue.Queue[tuple[npt.NDArray[np.float32], float]] = queue.Queue(max_chunks)
        self._process: subprocess.Popen[bytes] | None = None
        self._readers: list[threading.Thread] = []
        self._ready = threading.Event()
        self._error: str | None = None
        self._output: str | None = None
        self._overruns = 0
        #: True while macOS sends silence although another app plays sound.
        self.permission_suspect = False

    # ------------------------------------------------------------ Source

    @property
    def device_name(self) -> str | None:
        return THIS_MAC

    @property
    def output_device(self) -> str | None:
        """The Mac's current output (speakers, headphones…), once known."""
        return self._output

    @property
    def overruns(self) -> int:
        return self._overruns

    def start(self) -> None:
        if self._process is not None:
            return
        argv = [str(self._helper)]
        for pid in self._exclude:
            argv += ["--exclude-pid", str(pid)]
        self._ready.clear()
        self._error = None
        try:
            process = self._spawn(argv)
        except OSError as exc:
            raise SourceUnavailableError(f"Could not start system audio capture: {exc}") from exc
        self._process = process
        if process.stdout is None or process.stderr is None:
            self._terminate()
            raise SourceUnavailableError("System audio capture could not be connected.")
        self._readers = [
            threading.Thread(
                target=self._read_audio, args=(process.stdout,), name="tap-audio", daemon=True
            ),
            threading.Thread(
                target=self._read_status, args=(process.stderr,), name="tap-status", daemon=True
            ),
        ]
        for reader in self._readers:
            reader.start()
        if not self._ready.wait(self._ready_timeout) or self._error is not None:
            message = self._error or "System audio capture did not start in time."
            self._terminate()
            raise SourceUnavailableError(f"{message} {START_HELP}")
        logger.info("System audio tap started", extra={"device": self._output})

    def read(self, timeout: float) -> Chunk | None:
        try:
            samples, captured_at = (
                self._queue.get(timeout=timeout) if timeout > 0 else self._queue.get_nowait()
            )
        except queue.Empty:
            return None
        return Chunk(samples=samples, captured_at=captured_at)

    def stop(self) -> None:
        """Stop the helper. Already-queued audio stays readable (drain with read)."""
        if self._process is not None:
            self._terminate()
            logger.info("System audio tap stopped")

    def restart(self) -> None:
        self._terminate()
        self.start()

    # ------------------------------------------------------------ helper I/O

    def _terminate(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        if process.stdin is not None:
            with contextlib.suppress(OSError):
                process.stdin.close()  # the helper exits when stdin closes
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
        for reader in self._readers:  # they end at EOF, now that the helper is gone
            reader.join(timeout=2)
        self._readers = []
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                stream.close()

    def _read_audio(self, stream: IO[bytes]) -> None:
        pending = b""
        while True:
            data = stream.read(self._chunk_bytes)
            if not data:
                return  # helper exited; the pipeline notices the silence
            pending += data
            usable = len(pending) - len(pending) % 4
            if usable < self._chunk_bytes:
                continue
            samples = np.frombuffer(pending[:usable], dtype=np.float32).copy()
            pending = pending[usable:]
            self._enqueue(samples)

    def _enqueue(self, samples: npt.NDArray[np.float32]) -> None:
        item = (samples, self._time())
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            with contextlib.suppress(queue.Empty):
                self._queue.get_nowait()
            self._overruns += 1
            self._queue.put_nowait(item)

    def _read_status(self, stream: IO[bytes]) -> None:
        for raw in stream:
            try:
                status = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(status, dict):
                continue
            self._on_status(status)  # pyright: ignore[reportUnknownArgumentType]
        if not self._ready.is_set():
            self._error = self._error or "System audio capture stopped unexpectedly."
            self._ready.set()

    def _on_status(self, status: dict[str, object]) -> None:
        event = status.get("event")
        if event in ("ready", "device_changed"):
            device = status.get("device")
            self._output = device if isinstance(device, str) else None
            if event == "device_changed":
                logger.info("System audio output changed", extra={"device": self._output})
            self._ready.set()
        elif event == "silent_while_playing":
            self.permission_suspect = True
            logger.warning("System audio tap hears silence while sound plays")
        elif event == "hearing":
            self.permission_suspect = False
        elif event == "error":
            code = status.get("code")
            message = status.get("message")
            logger.warning("System audio tap error", extra={"code": code})
            self._error = f"System audio capture failed: {message}"
            self._ready.set()
