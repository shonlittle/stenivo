"""The real Whisper with and without a word list, on synthetic speech (slow, macOS)."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile
import soxr

from stenivo.audio.types import Samples
from stenivo.config import default_data_dir
from stenivo.transcription.whisper import TERM_TOKENS, WhisperModelManager, WhisperTranscriber

NAMED = [
    ("I talked to Siobhan Kowalczyk about the Quorvia rollout.", 3),
    ("Can Nguyen send the Pelagora contract to Xiomara?", 3),
    ("The Zentrix dashboard still reads from ClickHouse.", 2),
]
TERMS = [
    "Siobhan", "Kowalczyk", "Quorvia", "Nguyen", "Pelagora", "Xiomara", "Zentrix", "ClickHouse",
    "Brelliant", "Tailscale", "Thijs", "Okta",
]  # fmt: skip
# Nothing listed is said here, but much of it sounds alike.
ORDINARY = [
    "It was a brilliant idea and everyone agreed.",
    "We need a quorum before we vote on the budget.",
    "She clicked on the house and looked at the scale.",
    "The tie is on the table next to the door.",
]
FILLER = [f"{a}{b}" for a in ("Mar", "Vel", "Tor", "Quin") for b in ("vane", "dexa", "umbra")]


def say(folder: Path, text: str) -> Samples:
    out = folder / "line.aiff"
    subprocess.run(["/usr/bin/say", "-v", "Samantha", "-o", str(out), text], check=True)  # noqa: S603
    data, rate = soundfile.read(out, dtype="float32")
    return soxr.resample(data, rate, 16_000).astype(np.float32)


@pytest.mark.slow
def test_a_word_list_fixes_names_and_leaves_other_speech_alone(tmp_path: Path) -> None:
    if shutil.which("say") is None:
        pytest.skip("needs macOS text-to-speech")
    manager = WhisperModelManager(default_data_dir() / "models", "small")
    if not manager.load_if_downloaded():
        pytest.skip("Whisper small model not downloaded")
    whisper = WhisperTranscriber(manager)
    terms = whisper.fit_terms(TERMS + FILLER)
    assert terms[: len(TERMS)] == TERMS
    context = "Thanks for joining. Let's go through the open points from last week."

    def heard(samples: Samples, words: list[str]) -> str:
        return whisper.transcribe(samples, language="en", prompt=context, terms=words).text

    def right(text: str) -> int:
        return sum(re.search(rf"\b{term}\b", text) is not None for term in TERMS)

    clips = [say(tmp_path, text) for text, _ in NAMED]
    assert sum(right(heard(clip, terms)) for clip in clips) >= 7  # of 8
    assert sum(right(heard(clip, [])) for clip in clips) <= 5

    for text in ORDINARY:
        clip = say(tmp_path, text)
        assert right(heard(clip, terms)) == 0
        assert heard(clip, terms) == heard(clip, [])

    # The fullest list and context Whisper is ever given, on its longest line.
    full = whisper.fit_terms([f"Zor{i}vexa" for i in range(200)])
    assert 20 < len(full) < TERM_TOKENS
    long_line = np.tile(clips[0], 12)[: 45 * 16_000]
    whisper.transcribe(long_line, language="en", prompt="Zorvexa " * 100, terms=full)
