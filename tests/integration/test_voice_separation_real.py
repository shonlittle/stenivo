"""Real voice model + Whisper on a synthetic two-voice conversation (slow, macOS)."""

from __future__ import annotations

import shutil

import pytest

from stenivo.config import default_data_dir
from stenivo.tools.speakers_check import measure
from stenivo.transcription.speakers import SpeakerModelManager
from stenivo.transcription.whisper import WhisperModelManager


@pytest.mark.slow
async def test_two_different_voices_are_told_apart() -> None:
    if shutil.which("say") is None:
        pytest.skip("needs macOS text-to-speech")
    models = default_data_dir() / "models"
    voices = SpeakerModelManager(models)
    if not voices.load_if_downloaded():
        pytest.skip("voice model not downloaded (Settings > Transcription)")
    whisper = WhisperModelManager(models, "base")
    if not whisper.load_if_downloaded():
        pytest.skip("Whisper base model not downloaded")

    report = await measure(whisper, voices, ["Samantha", "Junior"], rounds=1)

    # M9 acceptance: >= 90 % of words on the right speaker, >= 80 % of turns split.
    assert report.final_speakers == 2
    assert report.final_accuracy >= 0.9
    assert report.split / report.changes >= 0.8
