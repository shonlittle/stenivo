"""Voice separation for in-person meetings: one microphone, several people.

Each final line's audio gets a speaker embedding (voiceprint) from a small
local model (sherpa-onnx running 3D-Speaker's CAM++, trained on VoxCeleb;
~30 MB, about 20 ms per line on Apple silicon). Lines longer than a few
seconds are also scanned in 1 s windows, so a quick back-and-forth that the
silence segmenter merged into one line is split where the voice changes;
Whisper's word timings say which words fall on which side.

Voiceprints are biometric data (D11): they stay in memory for the meeting,
are used once more for the end-of-meeting re-cluster, then dropped. They are
never written to disk or logs.

The model is downloaded once, only when the user asks (``prepare``), and
checked against a pinned SHA-256.
"""

from __future__ import annotations

import bisect
import hashlib
import itertools
import logging
import os
import tempfile
import threading
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from stenivo.audio.types import SAMPLE_RATE, Samples
from stenivo.domain.speakers import (
    COUNTED_THRESHOLD,
    DEFAULT_THRESHOLD,
    SpeakerClusters,
    Vector,
    normalize,
    recluster,
    speaker_name,
    window_runs,
)
from stenivo.transcription.base import ModelNotReadyError, TranscriptionResult, Word
from stenivo.transcription.whisper import ModelState, ModelStatus

logger = logging.getLogger(__name__)

MODEL_NAME = "campplus-en-voxceleb"
MODEL_FILE = "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx"
MODEL_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    f"speaker-recongition-models/{MODEL_FILE}"  # sic: the release tag is misspelt
)
MODEL_SHA256 = "98daf9bcf1c8abf3db374fec4c27a5eda7c58705bb3f180d057b085a72a88bb5"
MODEL_BYTES = 29_596_979


class SpeakerEmbedder(Protocol):
    name: str

    def embed(self, samples: Samples) -> Vector:
        """Blocking; a unit-length voiceprint for this audio."""
        ...


# ------------------------------------------------------------------ model


Download = Callable[[str, Path], None]


def _download(url: str, target: Path) -> None:
    with urllib.request.urlopen(url, timeout=60) as response, target.open("wb") as out:  # noqa: S310 - fixed https URL
        while chunk := response.read(1 << 20):
            out.write(chunk)


class SpeakerModelManager:
    """Owns the voice model file and the loaded extractor; thread-safe."""

    def __init__(
        self,
        models_dir: Path,
        *,
        threads: int = 1,
        download: Download = _download,
        sha256: str = MODEL_SHA256,
    ) -> None:
        self.models_dir = models_dir / "speaker"
        self._threads = threads
        self._download = download
        self._sha256 = sha256
        self._lock = threading.Lock()
        self._extractor: Any = None
        self._state: ModelState = "missing"
        self._message: str | None = None

    @property
    def path(self) -> Path:
        return self.models_dir / MODEL_FILE

    def status(self) -> ModelStatus:
        with self._lock:
            state, message = self._state, self._message
        if state == "missing" and self.path.exists():
            state = "downloaded"
        return ModelStatus(provider="sherpa-onnx", model=MODEL_NAME, state=state, message=message)

    def prepare(self) -> None:
        """Download (if needed, verified) and load. Blocking; run it off the event loop."""
        with self._lock:
            if self._extractor is not None:
                return
            self._state = "loading" if self.path.exists() else "downloading"
            self._message = None
        try:
            if not self.path.exists():
                self._fetch()
            extractor = self._load()
        except Exception as exc:
            with self._lock:
                self._state = "error"
                self._message = f"Could not get the voice model: {exc}"
            logger.warning("Voice model failed", extra={"error": type(exc).__name__})
            raise ModelNotReadyError(str(exc)) from exc
        with self._lock:
            self._extractor = extractor
            self._state = "ready"
        logger.info("Voice model ready", extra={"model": MODEL_NAME})

    def _fetch(self) -> None:
        self.models_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.models_dir, 0o700)
        fd, name = tempfile.mkstemp(dir=self.models_dir, suffix=".part")
        os.close(fd)
        part = Path(name)
        try:
            logger.info("Downloading voice model", extra={"bytes": MODEL_BYTES})
            self._download(MODEL_URL, part)
            digest = hashlib.sha256(part.read_bytes()).hexdigest()
            if digest != self._sha256:
                raise ValueError("the download did not match its checksum")
            part.replace(self.path)
        finally:
            part.unlink(missing_ok=True)

    def _load(self) -> Any:
        import sherpa_onnx  # pyright: ignore[reportMissingTypeStubs]

        config: Any = sherpa_onnx.SpeakerEmbeddingExtractorConfig(  # pyright: ignore
            model=str(self.path), num_threads=self._threads
        )
        extractor: Any = sherpa_onnx.SpeakerEmbeddingExtractor(config)  # pyright: ignore
        return extractor  # pyright: ignore

    def load_if_downloaded(self) -> bool:
        """Load without any network access. True when the model is ready."""
        if self._extractor is not None:
            return True
        if not self.path.exists():
            return False
        try:
            self.prepare()
        except ModelNotReadyError:
            return False
        return True

    def embedder(self) -> SherpaEmbedder:
        if self._extractor is None:
            raise ModelNotReadyError("The voice model is not downloaded yet.")
        return SherpaEmbedder(self._extractor)


class SherpaEmbedder:
    name = MODEL_NAME

    def __init__(self, extractor: Any) -> None:
        self._extractor = extractor
        self._lock = threading.Lock()

    def embed(self, samples: Samples) -> Vector:
        with self._lock:
            stream = self._extractor.create_stream()
            stream.accept_waveform(SAMPLE_RATE, samples)
            stream.input_finished()
            return normalize(self._extractor.compute(stream))


class ToneEmbedder:
    """Fake for tests and demos: the voiceprint is the dominant pitch.

    Synthetic "voices" at different frequencies come out orthogonal.
    """

    name = "fake"
    bins = 64
    bin_hz = 25.0

    def embed(self, samples: Samples) -> Vector:
        vector = np.zeros(self.bins, dtype=np.float32)
        if len(samples) == 0:
            vector[0] = 1.0
            return vector
        spectrum = np.abs(np.fft.rfft(samples))
        peak_hz = float(np.argmax(spectrum[1:]) + 1) * SAMPLE_RATE / len(samples)
        vector[min(self.bins - 1, round(peak_hz / self.bin_hz))] = 1.0
        return vector


# -------------------------------------------------------------- separator

WINDOW_SECONDS = 1.0
HOP_SECONDS = 0.5
# Only lines at least this long are scanned for a change of voice.
SPLIT_MIN_SECONDS = 2.5


@dataclass(frozen=True)
class Turn:
    """One speaker's part of a line (seconds from the line's start)."""

    start_s: float
    end_s: float
    text: str
    label: str
    refs: tuple[int, ...]  # voiceprints behind it, for the final re-cluster


class SpeakerSeparator:
    """Per meeting: labels lines and splits them between speakers.

    ``split`` runs on the transcription worker thread, one line at a time.
    """

    def __init__(
        self,
        embedder: SpeakerEmbedder,
        *,
        threshold: float = DEFAULT_THRESHOLD,
        max_speakers: int | None = None,
        first_index: int = 0,
        prefix: str = "Speaker",
    ) -> None:
        self._embedder = embedder
        if max_speakers is not None:
            threshold = max(threshold, COUNTED_THRESHOLD)
        self._clusters = SpeakerClusters(threshold, max_speakers)
        self._threshold = threshold
        self._expected = max_speakers
        self._first = first_index
        self._prefix = prefix
        self._embeddings: list[Vector] = []
        self._seconds: list[float] = []
        self._online: list[int] = []
        self._segments: dict[int, tuple[int, ...]] = {}

    @property
    def speakers(self) -> int:
        return len(self._clusters)

    def label(self, index: int) -> str:
        return speaker_name(self._first + index, self._prefix)

    def split(self, samples: Samples, result: TranscriptionResult) -> list[Turn]:
        duration = len(samples) / SAMPLE_RATE
        words = _words(result)
        if not words:
            return []
        spans = self._spans(samples, duration)
        bounds = [end for _, end in spans[:-1]]
        by_span: list[list[Word]] = [[] for _ in spans]
        for word in words:  # every word lands somewhere, even if timed past the end
            by_span[bisect.bisect_right(bounds, (word.start_s + word.end_s) / 2)].append(word)
        turns: list[Turn] = []
        for (start, end), mine in zip(spans, by_span, strict=True):
            text = "".join(w.text for w in mine).strip()
            if not text:
                continue
            audio = samples[round(start * SAMPLE_RATE) : round(end * SAMPLE_RATE)]
            ref = self._remember(audio, end - start)
            label = self.label(self._online[ref])
            if turns and turns[-1].label == label:
                last = turns.pop()
                turns.append(
                    Turn(last.start_s, end, f"{last.text} {text}", label, (*last.refs, ref))
                )
            else:
                turns.append(Turn(start, end, text, label, (ref,)))
        return turns

    def bind(self, refs: Sequence[int], segment_id: int) -> None:
        """Link a saved segment to the voiceprints behind it."""
        self._segments[segment_id] = tuple(refs)

    def restore(self, samples: Samples, segment_id: int) -> None:
        """Hear a line saved earlier again: voiceprints don't outlive the app (D11)."""
        self.bind([self._remember(samples, len(samples) / SAMPLE_RATE)], segment_id)

    def final_labels(self) -> dict[int, str]:
        """Settled label per saved segment, after seeing the whole meeting."""
        if not self._embeddings:
            return {}
        final = recluster(
            self._embeddings,
            self._seconds,
            self._online,
            threshold=self._threshold,
            expected=self._expected,
        )
        labels: dict[int, str] = {}
        for segment_id, refs in self._segments.items():
            votes: dict[int, float] = {}
            for ref in refs:
                votes[final[ref]] = votes.get(final[ref], 0.0) + self._seconds[ref]
            labels[segment_id] = self.label(max(votes, key=lambda k: votes[k]))
        return labels

    def forget(self) -> None:
        """Drop every voiceprint (D11)."""
        self._embeddings.clear()
        self._seconds.clear()
        self._online.clear()
        self._segments.clear()
        self._clusters = SpeakerClusters(self._threshold, self._expected)

    def _remember(self, audio: Samples, seconds: float) -> int:
        embedding = self._embedder.embed(audio)
        self._online.append(self._clusters.assign(embedding, seconds))
        self._embeddings.append(embedding)
        self._seconds.append(seconds)
        return len(self._embeddings) - 1

    def _spans(self, samples: Samples, duration: float) -> list[tuple[float, float]]:
        if duration < SPLIT_MIN_SECONDS:
            return [(0.0, duration)]
        win = round(WINDOW_SECONDS * SAMPLE_RATE)
        hop = round(HOP_SECONDS * SAMPLE_RATE)
        starts = list(range(0, len(samples) - win + 1, hop))
        trial = self._clusters.copy()  # windows must not move the real speakers
        labels = [
            trial.assign(self._embedder.embed(samples[s : s + win]), WINDOW_SECONDS) for s in starts
        ]
        runs = window_runs(labels)
        if len(runs) < 2:
            return [(0.0, duration)]
        bounds = [
            (starts[last] + win + starts[last + 1]) / 2 / SAMPLE_RATE for _, _, last in runs[:-1]
        ]
        edges = [0.0, *bounds, duration]
        return list(itertools.pairwise(edges))


def _words(result: TranscriptionResult) -> list[Word]:
    """Word timings, or whole segments as coarse 'words' when a provider has none."""
    words: list[Word] = []
    for segment in result.segments:
        if segment.words:
            words.extend(segment.words)
        elif segment.text.strip():
            words.append(Word(segment.start_s, segment.end_s, f" {segment.text.strip()}"))
    return words
