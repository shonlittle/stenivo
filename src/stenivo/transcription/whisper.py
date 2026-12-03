"""Local transcription with faster-whisper (CTranslate2, int8 on CPU).

Replaces the Interview Assistant's ``openai-whisper`` + PyTorch: same models,
several times faster, no torch. Audio never leaves the Mac.

The model is downloaded once, only when the user asks (``prepare``), into the
private data folder. Transcription never triggers a download by itself.
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from stenivo.audio.types import Samples
from stenivo.transcription.base import (
    ModelNotReadyError,
    ResultSegment,
    TranscriptionError,
    TranscriptionResult,
)

logger = logging.getLogger(__name__)

# No usage telemetry to Hugging Face from the model hub client.
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

ModelState = Literal["missing", "downloaded", "downloading", "loading", "ready", "error"]


class ModelStatus(BaseModel):
    provider: str = "faster-whisper"
    is_local: bool = True
    model: str
    state: ModelState
    message: str | None = None


class WhisperModelManager:
    """Owns the (single) loaded model; thread-safe."""

    def __init__(self, models_dir: Path, model_size: str) -> None:
        self.models_dir = models_dir
        self.model_size = model_size
        self._lock = threading.Lock()
        self._model: Any = None
        self._state: ModelState = "missing"
        self._message: str | None = None

    def status(self) -> ModelStatus:
        with self._lock:
            state, message = self._state, self._message
        if state == "missing" and self._is_downloaded():
            state = "downloaded"  # on disk; loads when a meeting starts
        return ModelStatus(model=self.model_size, state=state, message=message)

    def _is_downloaded(self) -> bool:
        # Heavy import, deferred until the model is needed.
        from faster_whisper.utils import download_model  # pyright: ignore[reportMissingTypeStubs]

        try:
            download_model(self.model_size, cache_dir=str(self.models_dir), local_files_only=True)
        except Exception:
            return False
        return True

    def prepare(self) -> None:
        """Download (if needed) and load the model. Blocking; run it off the event loop."""
        with self._lock:
            if self._model is not None:
                return
            self._state = "loading" if self._is_downloaded() else "downloading"
            self._message = None
        try:
            from faster_whisper import WhisperModel  # pyright: ignore[reportMissingTypeStubs]

            self.models_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(self.models_dir, 0o700)
            logger.info("Loading Whisper model", extra={"model": self.model_size})
            model = WhisperModel(
                self.model_size,
                device="cpu",
                compute_type="int8",
                download_root=str(self.models_dir),
            )
        except Exception as exc:
            with self._lock:
                self._state = "error"
                self._message = f"Could not load the {self.model_size} model: {exc}"
            logger.exception("Whisper model failed to load")
            raise ModelNotReadyError(str(exc)) from exc
        with self._lock:
            self._model = model
            self._state = "ready"
            self._message = None
        logger.info("Whisper model ready", extra={"model": self.model_size})

    def load_if_downloaded(self) -> bool:
        """Load without any network access. True when the model is ready."""
        if self._model is not None:
            return True
        if not self._is_downloaded():
            return False
        self.prepare()
        return True

    @property
    def model(self) -> Any:
        if self._model is None:
            raise ModelNotReadyError(
                f"The {self.model_size} speech model is not downloaded yet. "
                "Download it in Settings > Transcription."
            )
        return self._model


class WhisperTranscriber:
    name = "faster-whisper"
    is_local = True

    def __init__(self, manager: WhisperModelManager, *, beam_size: int = 1) -> None:
        self._manager = manager
        self._beam_size = beam_size

    def transcribe(
        self, samples: Samples, *, language: str, prompt: str | None = None
    ) -> TranscriptionResult:
        model = self._manager.model
        try:
            segments, info = model.transcribe(
                samples,
                language=language.split("-")[0],
                task="transcribe",
                beam_size=self._beam_size,
                initial_prompt=prompt or None,
                condition_on_previous_text=False,  # each utterance stands alone
                vad_filter=False,  # we already segment on silence
                without_timestamps=False,
            )
            parsed = [
                ResultSegment(
                    start_s=s.start,
                    end_s=s.end,
                    text=s.text,
                    no_speech_prob=s.no_speech_prob,
                    avg_logprob=s.avg_logprob,
                )
                for s in segments  # generator: decoding happens here
            ]
        except Exception as exc:
            raise TranscriptionError(f"Whisper failed: {exc}") from exc
        return TranscriptionResult(segments=parsed, language=info.language)
