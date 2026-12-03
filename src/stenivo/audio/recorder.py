"""Optional raw-audio retention: one FLAC file per source per recording span.

Off by default (privacy). Files live under ``<data_dir>/audio/<meeting_id>/``
and are registered in ``audio_files`` by the caller so retention and meeting
deletion remove them.
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import soundfile  # pyright: ignore[reportMissingTypeStubs]

from stenivo.audio.types import SAMPLE_RATE, Samples
from stenivo.domain.enums import AudioSource

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RecordedFile:
    source: AudioSource
    relative_path: str  # relative to the data directory
    bytes: int


class FlacRecorder:
    def __init__(self, data_dir: Path, meeting_id: str) -> None:
        self._data_dir = data_dir
        self._dir = data_dir / "audio" / meeting_id
        self._stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        self._files: dict[AudioSource, soundfile.SoundFile] = {}
        self._paths: dict[AudioSource, Path] = {}
        self._lock = threading.Lock()
        self._closed = False

    def write(self, source: AudioSource, samples: Samples) -> None:
        """Called from pipeline threads; each source writes its own file."""
        if self._closed:
            return
        handle = self._files.get(source)
        if handle is None:
            with self._lock:
                handle = self._files.get(source) or self._open(source)
        handle.write(samples)

    def _open(self, source: AudioSource) -> soundfile.SoundFile:
        self._dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self._dir, 0o700)
        path = self._dir / f"{self._stamp}-{source.value}.flac"
        handle = soundfile.SoundFile(
            path, mode="w", samplerate=SAMPLE_RATE, channels=1, format="FLAC", subtype="PCM_16"
        )
        os.chmod(path, 0o600)
        self._files[source] = handle
        self._paths[source] = path
        return handle

    def close(self) -> list[RecordedFile]:
        with self._lock:
            self._closed = True
            files = list(self._files.items())
            self._files.clear()
        recorded: list[RecordedFile] = []
        for source, handle in files:
            handle.close()
            path = self._paths[source]
            recorded.append(
                RecordedFile(
                    source=source,
                    relative_path=str(path.relative_to(self._data_dir)),
                    bytes=path.stat().st_size,
                )
            )
        if recorded:
            logger.info("Raw audio saved", extra={"files": len(recorded)})
        return recorded
