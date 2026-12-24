"""Reading a recording from a file (M24): check it, level it, cut it into lines.

PyAV (FFmpeg, which faster-whisper already uses) decodes anything we accept,
including the sound of a video, to the 16 kHz mono float32 a live source
delivers. The file is always read in blocks, never held in memory.

A phone on a table is far quieter than a call, and a room is rarely silent,
so the live segmenter's fixed silence threshold loses quiet speech and never
ends a line over steady noise. A first pass therefore measures the whole file:
one gain brings speech to the level of live audio, and the threshold follows
the file's own noise floor.

Everything here is blocking; callers use a worker thread.
"""

from __future__ import annotations

import threading
from collections.abc import Generator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import av
import numpy as np

from stenivo.audio.segmenter import SegmenterConfig, UtteranceSegmenter
from stenivo.audio.types import SAMPLE_RATE, Samples, Utterance
from stenivo.domain.enums import AudioSource

BLOCK = SAMPLE_RATE // 10  # 0.1 s, about what a live source delivers
MAX_SECONDS = 6 * 3600.0
EXTENSIONS = frozenset(
    {".m4a", ".mp3", ".wav", ".aiff", ".aif", ".flac", ".ogg", ".opus", ".mp4", ".mov"}
)
# Imported lines have one source: the in-person path (voice separation) uses it too.
IMPORT_SOURCE = AudioSource.MIC

TARGET_LOUD = 0.12  # frame RMS of loud speech after the gain
MAX_GAIN = 100.0
MIN_LOUD = 1e-4  # below this there is no signal at all
SPEECH_OVER_FLOOR = 3.0  # speech stands out from the room; steady noise doesn't
FLOOR_MARGIN = 1.6
# Less than this share of the stated length could be read: say so.
COMPLETE_SHARE = 0.95


class AudioFileError(Exception):
    """This file can't be imported; the message is shown to the user."""


class NotAudioError(AudioFileError):
    def __init__(self) -> None:
        super().__init__("This file has no sound Stenivo can read. It may be damaged.")


class TooLongError(AudioFileError):
    def __init__(self) -> None:
        super().__init__(f"This recording is longer than {MAX_SECONDS / 3600:.0f} hours.")


class NoSpeechError(AudioFileError):
    def __init__(self) -> None:
        super().__init__("No speech was found in this file: it is silent or only noise.")


@dataclass(frozen=True)
class AudioFileInfo:
    seconds: float  # what could be read
    stated_seconds: float | None  # what the file says
    recorded_at: datetime | None
    gain: float
    silence_rms: float

    @property
    def incomplete(self) -> bool:
        return (
            self.stated_seconds is not None and self.seconds < self.stated_seconds * COMPLETE_SHARE
        )


def read_blocks(path: Path) -> Generator[Samples]:
    """The file's sound as 16 kHz mono blocks; damaged packets are skipped."""
    try:
        with av.open(str(path)) as container:
            if not container.streams.audio:
                raise NotAudioError
            resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
            pending = np.zeros(0, dtype=np.float32)
            for frame in _decoded(container, resampler):
                pending = np.concatenate([pending, frame])
                whole = len(pending) - len(pending) % BLOCK
                for start in range(0, whole, BLOCK):
                    yield pending[start : start + BLOCK]
                pending = pending[whole:]
            if len(pending):
                yield pending
    except av.error.FFmpegError as exc:  # pyright: ignore
        raise NotAudioError from exc


def _decoded(container: Any, resampler: Any) -> Generator[Samples]:
    for packet in container.demux(audio=0):
        try:
            frames = packet.decode()
        except av.error.InvalidDataError:  # pyright: ignore
            continue  # a damaged part: read on after it
        for frame in frames:
            for out in resampler.resample(frame):
                yield out.to_ndarray().reshape(-1)
    for out in resampler.resample(None):
        yield out.to_ndarray().reshape(-1)


def inspect(path: Path, *, now: datetime | None = None) -> AudioFileInfo:
    """Read the whole file once: length, date and levels. Raises ``AudioFileError``."""
    stated, recorded_at = _headers(path, now or datetime.now(UTC))
    if stated is not None and stated > MAX_SECONDS:
        raise TooLongError
    levels: list[float] = []
    samples = 0
    for block in read_blocks(path):
        samples += len(block)
        if samples > MAX_SECONDS * SAMPLE_RATE:
            raise TooLongError
        levels.append(float(np.sqrt(np.mean(block**2))))
    if not levels:
        raise NotAudioError
    gain, silence_rms = levelling(levels)
    return AudioFileInfo(
        seconds=samples / SAMPLE_RATE,
        stated_seconds=stated,
        recorded_at=recorded_at,
        gain=gain,
        silence_rms=silence_rms,
    )


def levelling(levels: list[float]) -> tuple[float, float]:
    """(gain, silence threshold after the gain) from the RMS of each block."""
    loud = float(np.percentile(levels, 95))
    floor = float(np.percentile(levels, 5))
    if max(levels) < MIN_LOUD:
        raise NoSpeechError
    if loud < MIN_LOUD or loud < floor * SPEECH_OVER_FLOOR:
        # Mostly quiet with a little speech: judge by its loudest moments instead.
        loud = float(np.percentile(levels, 99.5))
        if loud < MIN_LOUD or loud < floor * SPEECH_OVER_FLOOR:
            raise NoSpeechError
    gain = min(MAX_GAIN, TARGET_LOUD / loud)
    return gain, max(SegmenterConfig().silence_rms, floor * gain * FLOOR_MARGIN)


def _headers(path: Path, now: datetime) -> tuple[float | None, datetime | None]:
    try:
        with av.open(str(path)) as container:
            if not container.streams.audio:
                raise NotAudioError
            stated = container.duration / 1_000_000 if container.duration else None
            tags = {**container.metadata, **container.streams.audio[0].metadata}
    except av.error.FFmpegError as exc:  # pyright: ignore
        raise NotAudioError from exc
    return stated, _recorded_at(tags.get("creation_time"), now)


def _recorded_at(value: str | None, now: datetime) -> datetime | None:
    if not value:
        return None
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return None
    at = at.replace(tzinfo=UTC) if at.tzinfo is None else at.astimezone(UTC)
    # Tools write 1904 or 1970 when they don't know; a clock can run ahead.
    return at if at.year >= 2000 and at <= now + timedelta(minutes=5) else None


class UtteranceReader:
    """Lines of a file in order, levelled. The same file always gives the same
    lines, so an import can continue where it stopped."""

    def __init__(self, path: Path, *, gain: float, silence_rms: float) -> None:
        self._blocks = read_blocks(path)
        self._gain = gain
        self._segmenter = UtteranceSegmenter(
            IMPORT_SOURCE, SegmenterConfig(silence_rms=silence_rms)
        )
        self._offset = 0
        self._done = False
        self._lock = threading.Lock()  # close() waits for a read still running

    def next(self) -> Utterance | None:
        """The next line, or ``None`` at the end of the file."""
        with self._lock:
            while not self._done:
                block = next(self._blocks, None)
                if block is None:
                    self._done = True
                    return self._segmenter.flush()
                levelled = np.clip(block * self._gain, -1.0, 1.0).astype(np.float32)
                utterance = self._segmenter.feed(levelled, self._offset)
                self._offset += len(block)
                if utterance is not None:
                    return utterance
            return None

    def close(self) -> None:
        with self._lock:
            self._done = True
            self._blocks.close()
