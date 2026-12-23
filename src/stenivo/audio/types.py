"""Audio data and event types shared by sources, pipelines and consumers."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

import numpy as np
import numpy.typing as npt

from stenivo.domain.enums import AudioSource

Samples = npt.NDArray[np.float32]

#: All audio inside Stenivo is mono float32 in [-1, 1] at this rate.
SAMPLE_RATE = 16_000


def ms_to_samples(ms: float) -> int:
    return round(ms * SAMPLE_RATE / 1000)


def samples_to_ms(samples: int) -> int:
    return round(samples * 1000 / SAMPLE_RATE)


@dataclass(frozen=True)
class Chunk:
    """A block of mono 16 kHz samples from one source."""

    samples: Samples
    captured_at: float  # time.monotonic() when the block arrived


@dataclass(frozen=True)
class Utterance:
    """One pause-delimited stretch of speech, timed on the meeting clock."""

    source: AudioSource
    start_ms: int
    end_ms: int
    samples: Samples = field(repr=False)

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


class SourceState(StrEnum):
    STARTING = "starting"
    ACTIVE = "active"
    PAUSED = "paused"
    LOST = "lost"  # device vanished or stopped delivering audio; retrying
    STOPPED = "stopped"


WarningCode = Literal[
    "no_system_audio",  # system source silent since start (routing problem)
    "system_audio_lost",  # system source went silent mid-meeting
    "system_audio_permission",  # tap: exact silence while another app plays (M10)
    "app_not_heard",  # tap: only one app is recorded and it is silent or gone (M23)
    "mic_permission",  # mic delivers exact digital silence: permission denied?
    "device_lost",
    "overrun",  # consumer too slow; oldest audio dropped
    "slept",  # the Mac slept during the recording (raised by the session controller)
]


@dataclass(frozen=True)
class LevelEvent:
    source: AudioSource
    level: float  # 0..1 for meters (perceptual, from dBFS)
    peak: float  # 0..1, decaying peak hold


@dataclass(frozen=True)
class StatusEvent:
    source: AudioSource
    state: SourceState
    device_name: str | None = None
    message: str | None = None


@dataclass(frozen=True)
class WarningEvent:
    source: AudioSource
    code: WarningCode
    message: str
    active: bool = True  # False clears a previously raised warning


@dataclass(frozen=True)
class UtteranceEvent:
    utterance: Utterance


@dataclass(frozen=True)
class PartialEvent:
    """Speech so far in an utterance that has not ended yet (for interim text)."""

    utterance: Utterance


AudioEvent = LevelEvent | StatusEvent | WarningEvent | UtteranceEvent | PartialEvent
