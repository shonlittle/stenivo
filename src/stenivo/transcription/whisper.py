"""Local transcription with faster-whisper (CTranslate2: Apple GPU or int8 on CPU).

Replaces the Interview Assistant's ``openai-whisper`` + PyTorch: same models,
several times faster, no torch. Audio never leaves the Mac.

The model is downloaded once, only when the user asks (``prepare``), into the
private data folder. Transcription never triggers a download by itself.
"""

from __future__ import annotations

import logging
import os
import platform
import sys
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from stenivo.audio.types import SAMPLE_RATE, Samples
from stenivo.domain.terms import fit_terms, join_terms
from stenivo.transcription.base import (
    ModelNotReadyError,
    ResultSegment,
    TranscriptionError,
    TranscriptionResult,
    Word,
)

logger = logging.getLogger(__name__)

# No usage telemetry to Hugging Face from the model hub client.
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

WhisperDevice = Literal["auto", "cpu", "mps"]

ModelState = Literal["missing", "downloaded", "downloading", "loading", "ready", "error"]


class ModelStatus(BaseModel):
    provider: str = "faster-whisper"
    is_local: bool = True
    model: str
    state: ModelState
    message: str | None = None


class WhisperModelManager:
    """Owns the (single) loaded model; thread-safe."""

    def __init__(
        self,
        models_dir: Path,
        model_size: str,
        *,
        threads: int = 0,
        device: WhisperDevice = "auto",
    ) -> None:
        self.models_dir = models_dir
        self.model_size = model_size
        self._threads = threads
        self._device: WhisperDevice = device
        self.loaded_device: str | None = None
        self._lock = threading.Lock()
        self._model: Any = None
        self._state: ModelState = "missing"
        self._message: str | None = None

    def status(self) -> ModelStatus:
        with self._lock:
            size, state, message = self.model_size, self._state, self._message
        if state == "missing" and self._is_downloaded(size):
            state = "downloaded"  # on disk; loads when a meeting starts
        return ModelStatus(model=size, state=state, message=message)

    def use(self, model_size: str) -> None:
        """Switch to another model size (from Settings); it loads on next use.

        A meeting already recording keeps the model its transcriber was given.
        """
        with self._lock:
            if model_size == self.model_size:
                return
            self.model_size = model_size
            self._model = None
            self._state = "missing"
            self._message = None
        logger.info("Whisper model selected", extra={"model": model_size})

    def _is_downloaded(self, size: str) -> bool:
        # Heavy import, deferred until the model is needed.
        from faster_whisper.utils import download_model  # pyright: ignore[reportMissingTypeStubs]

        try:
            download_model(size, cache_dir=str(self.models_dir), local_files_only=True)
        except Exception:
            return False
        return True

    def prepare(self) -> None:
        """Download (if needed) and load the model. Blocking; run it off the event loop."""
        with self._lock:
            if self._model is not None:
                return
            size = self.model_size
        downloaded = self._is_downloaded(size)
        with self._lock:
            if size == self.model_size:
                self._state = "loading" if downloaded else "downloading"
                self._message = None
        try:
            from faster_whisper import WhisperModel  # pyright: ignore[reportMissingTypeStubs]

            self.models_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(self.models_dir, 0o700)
            logger.info("Loading Whisper model", extra={"model": size})
            model, device = self._load(WhisperModel, size)
        except Exception as exc:
            with self._lock:
                if size == self.model_size:
                    self._state = "error"
                    self._message = f"Could not load the {size} model: {exc}"
            logger.exception("Whisper model failed to load")
            raise ModelNotReadyError(str(exc)) from exc
        with self._lock:
            if size != self.model_size:
                return  # another size was chosen meanwhile; this one stays on disk
            self._model = model
            self.loaded_device = device
            self._state = "ready"
            self._message = None
        logger.info("Whisper model ready", extra={"model": size, "device": device})

    def _load(self, factory: Any, size: str) -> tuple[Any, str]:
        """Apple GPU (Metal) when available: about 2-3x faster than the CPU and
        leaves the CPU to the video call. CTranslate2 calls it experimental, so
        any failure to load there falls back to int8 on the CPU."""
        common: dict[str, Any] = {"download_root": str(self.models_dir)}
        if resolve_device(self._device) == "mps":
            try:
                return factory(size, device="mps", compute_type="float16", **common), "mps"
            except Exception as exc:
                logger.warning(
                    "Apple GPU unavailable for Whisper; using the CPU",
                    extra={"error": type(exc).__name__},
                )
        model = factory(
            size, device="cpu", compute_type="int8", cpu_threads=self._threads, **common
        )
        return model, "cpu"

    def load_if_downloaded(self) -> bool:
        """Load without any network access. True when the model is ready."""
        if self._model is not None:
            return True
        if not self._is_downloaded(self.model_size):
            return False
        self.prepare()
        return self._model is not None

    @property
    def model(self) -> Any:
        if self._model is None:
            raise ModelNotReadyError(
                f"The {self.model_size} speech model is not downloaded yet. "
                "Download it in Settings > Transcription."
            )
        return self._model


def resolve_device(device: WhisperDevice) -> str:
    """``auto`` means the Apple GPU on Apple silicon Macs, else the CPU."""
    if device != "auto":
        return device
    return "mps" if sys.platform == "darwin" and platform.machine() == "arm64" else "cpu"


# Final lines are what's kept, so they get beam search (several candidate
# wordings compared); live lines are replaced seconds later and stay greedy.
FINAL_BEAM_SIZE = 5
# Live lines are replaced seconds later: one greedy pass, no retries.
FALLBACK_TEMPERATURES = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)
# Fast speech is about 3-4 words (5-6 tokens) a second; allow twice that
# plus timestamp tokens. The context prompt may take up to half of Whisper's
# 448-token window and faster-whisper rejects a prompt + cap above it.
TOKENS_PER_SECOND = 12
TOKENS_BASE = 16
WHISPER_MAX_TOKENS = 448 // 2 - 4
# Names and terms (M25) share the prompt's half of the window with the
# previous text, so they get most of it and the text is cut to what is left.
WHISPER_PROMPT_TOKENS = 448 // 2 - 1
TERM_TOKENS = 160


def max_new_tokens(audio_seconds: float) -> int:
    return min(WHISPER_MAX_TOKENS, TOKENS_BASE + round(TOKENS_PER_SECOND * audio_seconds))


SLOW_CALL_SECONDS = 5.0


class WhisperTranscriber:
    name = "faster-whisper"
    is_local = True

    def __init__(
        self,
        manager: WhisperModelManager,
        *,
        beam_size: int = FINAL_BEAM_SIZE,
        interim_beam_size: int = 1,
    ) -> None:
        # Hold the model itself: switching sizes in Settings mid-meeting must
        # not pull it out from under a recording.
        self._model = manager.model
        self._beam_size = beam_size
        self._interim_beam_size = interim_beam_size

    def _tokens(self, text: str) -> list[int]:
        # As faster-whisper encodes prompts and hotwords: a leading space, no markers.
        return self._model.hf_tokenizer.encode(" " + text.strip(), add_special_tokens=False).ids

    def fit_terms(self, terms: Sequence[str]) -> list[str]:
        return fit_terms(terms, lambda text: len(self._tokens(text)), TERM_TOKENS)

    def _hints(self, prompt: str | None, terms: Sequence[str]) -> dict[str, Any]:
        """Previous text and terms; together never more than Whisper accepts."""
        if not terms:
            return {"initial_prompt": prompt or None}
        words = join_terms(terms)
        left = max(0, WHISPER_PROMPT_TOKENS - len(self._tokens(words)))
        previous = self._tokens(prompt)[-left:] if prompt and left else []
        return {"initial_prompt": previous or None, "hotwords": words}

    def beam_for(self, *, interim: bool) -> int:
        return self._interim_beam_size if interim else self._beam_size

    def transcribe(
        self,
        samples: Samples,
        *,
        language: str,
        prompt: str | None = None,
        interim: bool = False,
        word_timestamps: bool = False,
        terms: Sequence[str] = (),
    ) -> TranscriptionResult:
        model = self._model
        started = time.monotonic()
        try:
            segments, info = model.transcribe(
                samples,
                language=language.split("-")[0],
                task="transcribe",
                beam_size=self.beam_for(interim=interim),
                # A fragment can send Whisper into a repetition loop up to its
                # 448-token limit, retried at each fallback temperature: one
                # live line then took 10-40 s and held up every final behind it.
                max_new_tokens=max_new_tokens(len(samples) / SAMPLE_RATE),
                temperature=0.0 if interim else FALLBACK_TEMPERATURES,
                **self._hints(prompt, terms),
                condition_on_previous_text=False,  # each utterance stands alone
                vad_filter=False,  # we already segment on silence
                without_timestamps=False,
                word_timestamps=word_timestamps,
            )
            parsed = [
                ResultSegment(
                    start_s=s.start,
                    end_s=s.end,
                    text=s.text,
                    no_speech_prob=s.no_speech_prob,
                    avg_logprob=s.avg_logprob,
                    words=tuple(
                        Word(w.start, w.end, w.word) for w in getattr(s, "words", None) or ()
                    ),
                )
                for s in segments  # generator: decoding happens here
            ]
        except Exception as exc:
            raise TranscriptionError(f"Whisper failed: {exc}") from exc
        elapsed = time.monotonic() - started
        audio_s = len(samples) / SAMPLE_RATE
        if elapsed > max(SLOW_CALL_SECONDS, audio_s):
            # Sizes and timings only, never text.
            logger.warning(
                "Slow transcription",
                extra={
                    "seconds": round(elapsed, 2),
                    "audio_seconds": round(audio_s, 2),
                    "interim": interim,
                    "segments": len(parsed),
                    "chars": sum(len(s.text) for s in parsed),
                },
            )
        return TranscriptionResult(segments=parsed, language=info.language)
