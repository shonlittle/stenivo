"""Import a spoken file with the real Whisper and voice models (slow, macOS)."""

from __future__ import annotations

import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
import soundfile
import soxr

from stenivo.config import Settings, default_data_dir
from stenivo.domain.enums import MeetingStatus
from stenivo.domain.imports import ImportRequest
from stenivo.llm.fake import DemoLLMProvider
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides, Services
from stenivo.transcription.speakers import SpeakerModelManager
from stenivo.transcription.whisper import WhisperModelManager
from tests.audio_fakes import silence
from tests.integration.test_imports import send
from tests.unit.test_audio_files import encode

TURNS = [
    ("Samantha", "Good morning, shall we start with the budget for the spring campaign?"),
    ("Junior", "Yes. I think we should move some of the money from print to online."),
    ("Samantha", "I agree. Let us decide on the exact numbers before the end of the week."),
    ("Junior", "Then I will send you the new figures tomorrow morning."),
]


def spoken(folder: Path) -> np.ndarray:
    parts = [silence(0.5)]
    for i, (voice, text) in enumerate(TURNS):
        out = folder / f"{i}.aiff"
        subprocess.run(["/usr/bin/say", "-v", voice, "-o", str(out), text], check=True)  # noqa: S603
        data, rate = soundfile.read(out, dtype="float32")
        parts += [soxr.resample(data, rate, 16_000).astype(np.float32), silence(1.5)]
    return np.concatenate(parts)


@pytest.mark.slow
@pytest.mark.parametrize("gain", [1.0, 0.03], ids=["normal", "quiet"])
async def test_a_real_import(tmp_path: Path, settings: Settings, gain: float) -> None:
    models = default_data_dir() / "models"
    if shutil.which("say") is None:
        pytest.skip("needs macOS text-to-speech")
    if not WhisperModelManager(models, "small").load_if_downloaded():
        pytest.skip("Whisper small model not downloaded")
    if not SpeakerModelManager(models).load_if_downloaded():
        pytest.skip("voice model not downloaded")
    settings.data_dir.mkdir(parents=True)
    (settings.data_dir / "models").symlink_to(models)

    svc = await Services.start(
        settings,
        MemorySecretStore(),
        overrides=Overrides(llm_factory=lambda _user: DemoLLMProvider()),
    )
    try:
        await svc.settings.update({"whisper_model": "small"})
        path = encode(tmp_path / "memo.m4a", (spoken(tmp_path) * gain).astype(np.float32), "aac")
        upload = await send(svc, path, "memo.m4a")
        meeting = await svc.imports.create(
            ImportRequest(
                upload_id=upload.upload_id,
                title="Memo",
                recorded_at=datetime(2026, 12, 1, 9, tzinfo=UTC),
            )
        )
        await svc.imports.wait()
        snapshot = await svc.sessions.wait_finalized(meeting.id)
        assert snapshot.status is MeetingStatus.COMPLETED
        page = await svc.meetings.transcript(meeting.id, after_id=0, limit=100)
        said = " ".join(line.text.lower() for line in page.items)
        for word in ("budget", "print", "online", "numbers", "figures", "tomorrow"):
            assert word in said
        assert [line.speaker_label for line in page.items] == [
            "Speaker 1",
            "Speaker 2",
            "Speaker 1",
            "Speaker 2",
        ]
    finally:
        await svc.stop()
