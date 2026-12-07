"""Whisper decoding options and device choice (no model loaded)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from stenivo.transcription import whisper
from stenivo.transcription.whisper import (
    FALLBACK_TEMPERATURES,
    FINAL_BEAM_SIZE,
    WHISPER_MAX_TOKENS,
    WhisperModelManager,
    WhisperTranscriber,
    max_new_tokens,
    resolve_device,
)


class _Model:
    def __init__(self) -> None:
        self.beams: list[int] = []

    def transcribe(self, samples: Any, **kwargs: Any) -> tuple[list[Any], Any]:
        self.beams.append(kwargs["beam_size"])
        segment = SimpleNamespace(
            start=0.0, end=1.0, text=" hi", no_speech_prob=0.0, avg_logprob=0.0
        )
        return [segment], SimpleNamespace(language="en")


def test_finals_use_beam_search_and_interims_stay_greedy() -> None:
    model = _Model()
    transcriber = WhisperTranscriber(cast(Any, SimpleNamespace(model=model)))
    samples = np.zeros(16_000, dtype=np.float32)

    transcriber.transcribe(samples, language="en")
    transcriber.transcribe(samples, language="en", interim=True)

    assert FINAL_BEAM_SIZE > 1
    assert model.beams == [FINAL_BEAM_SIZE, 1]


def _manager(tmp_path: Any, device: str) -> WhisperModelManager:
    return WhisperModelManager(tmp_path, "small", device=cast(Any, device))


def test_auto_device_is_the_apple_gpu_only_on_apple_silicon(monkeypatch: Any) -> None:
    monkeypatch.setattr(whisper.sys, "platform", "darwin")
    monkeypatch.setattr(whisper.platform, "machine", lambda: "arm64")
    assert resolve_device("auto") == "mps"
    monkeypatch.setattr(whisper.platform, "machine", lambda: "x86_64")
    assert resolve_device("auto") == "cpu"
    assert resolve_device("cpu") == "cpu"


def test_gpu_load_failure_falls_back_to_the_cpu(tmp_path: Any) -> None:
    calls: list[str] = []

    def factory(size: str, *, device: str, compute_type: str, **_: Any) -> str:
        calls.append(f"{device}/{compute_type}")
        if device == "mps":
            raise RuntimeError("Metal unavailable")
        return "model"

    model, device = _manager(tmp_path, "mps")._load(factory, "small")  # pyright: ignore[reportPrivateUsage]
    assert (model, device) == ("model", "cpu")
    assert calls == ["mps/float16", "cpu/int8"]


def test_cpu_device_never_tries_the_gpu(tmp_path: Any) -> None:
    calls: list[str] = []

    def factory(size: str, *, device: str, compute_type: str, **_: Any) -> str:
        calls.append(device)
        return "model"

    assert _manager(tmp_path, "cpu")._load(factory, "small")[1] == "cpu"  # pyright: ignore[reportPrivateUsage]
    assert calls == ["cpu"]


def test_token_cap_follows_audio_length_within_whisper_limits() -> None:
    assert max_new_tokens(0.3) < max_new_tokens(2.0) < max_new_tokens(10.0)
    assert max_new_tokens(2.0) >= 2 * 6 * 2  # twice fast speech for 2 s
    assert max_new_tokens(600.0) == WHISPER_MAX_TOKENS
    assert WHISPER_MAX_TOKENS + 448 // 2 <= 448  # room for the longest context prompt


def test_interims_skip_temperature_retries_and_all_calls_are_capped() -> None:
    model = _RecordingModel()
    transcriber = WhisperTranscriber(cast(Any, SimpleNamespace(model=model)))
    samples = np.zeros(32_000, dtype=np.float32)
    transcriber.transcribe(samples, language="en")
    transcriber.transcribe(samples, language="en", interim=True)
    final, interim = model.kwargs
    assert final["temperature"] == FALLBACK_TEMPERATURES
    assert interim["temperature"] == 0.0
    assert final["max_new_tokens"] == interim["max_new_tokens"] == max_new_tokens(2.0)


class _RecordingModel(_Model):
    def __init__(self) -> None:
        super().__init__()
        self.kwargs: list[dict[str, Any]] = []

    def transcribe(self, samples: Any, **kwargs: Any) -> tuple[list[Any], Any]:
        self.kwargs.append(kwargs)
        return super().transcribe(samples, **kwargs)
