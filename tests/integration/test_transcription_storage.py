"""Transcript persistence, the transcription API and (opt-in) real Whisper."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from stenivo.config import Settings
from stenivo.domain.meeting import MeetingCreate, MeetingQuery
from stenivo.services import Services
from stenivo.storage import models as m
from stenivo.storage.transcripts import GAP_TEXT
from stenivo.transcription.whisper import WhisperModelManager, WhisperTranscriber


async def test_segments_gaps_and_provider_marking(services: Services) -> None:
    meeting = await services.meetings.create(MeetingCreate(), default_template_id="general")
    repo = services.transcripts
    seg = await repo.add_segment(
        meeting.id,
        source="system",
        speaker_label="Others",
        start_ms=0,
        end_ms=1500,
        text="Let's move the launch to March",
        provider="faster-whisper",
    )
    gap = await repo.add_gap(
        meeting.id, source="mic", speaker_label="Me", start_ms=1500, end_ms=3000
    )
    await repo.mark_provider(meeting.id, name="faster-whisper", is_local=True)

    page = await services.meetings.transcript(meeting.id, after_id=0, limit=10)
    assert [s.id for s in page.items] == [seg, gap]
    assert page.items[1].text == GAP_TEXT
    detail = await services.meetings.get(meeting.id)
    assert detail.transcription_provider == "faster-whisper"
    assert detail.used_external_processing is False
    hits = await services.meetings.list(MeetingQuery(q="launch march"))
    assert [i.id for i in hits.items] == [meeting.id]

    await repo.mark_provider(meeting.id, name="cloud", is_local=False)
    assert (await services.meetings.get(meeting.id)).used_external_processing is True
    async with services.db.session() as session:
        providers = list(await session.scalars(select(m.TranscriptSegment.provider)))
    assert providers == ["faster-whisper", "gap"]


async def test_transcription_api_reports_and_prepares(
    client: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert (await client.get("/api/transcription")).status_code == 401
    status = (await client.get("/api/transcription", headers=auth)).json()
    assert status["state"] == "missing"
    assert status["is_local"] is True
    assert status["model"] == "small"

    prepared: list[str] = []
    monkeypatch.setattr(WhisperModelManager, "prepare", lambda self: prepared.append("x"))
    response = await client.post("/api/transcription/prepare", headers=auth)
    assert response.status_code == 202
    for _ in range(50):
        if prepared:
            break
        await asyncio.sleep(0.01)
    assert prepared == ["x"]


def test_transcribe_without_model_never_downloads(tmp_path: Path) -> None:
    manager = WhisperModelManager(tmp_path / "models", "base")
    assert manager.status().state == "missing"
    assert manager.load_if_downloaded() is False
    assert not (tmp_path / "models").exists()


# ------------------------------------------------------------- real Whisper


def _real_model(settings: Settings) -> WhisperModelManager:
    from stenivo.config import default_data_dir

    manager = WhisperModelManager(default_data_dir() / "models", "base")
    if not manager.load_if_downloaded():
        pytest.skip("Whisper base model not downloaded (run stenivo-transcribe-check --prepare)")
    return manager


@pytest.mark.slow
def test_real_whisper_transcribes_speech(tmp_path: Path, settings: Settings) -> None:
    if shutil.which("say") is None:
        pytest.skip("needs macOS text-to-speech")
    import numpy as np
    import soundfile  # pyright: ignore[reportMissingTypeStubs]
    import soxr  # pyright: ignore[reportMissingTypeStubs]

    manager = _real_model(settings)
    aiff = tmp_path / "speech.aiff"
    subprocess.run(  # noqa: S603
        ["/usr/bin/say", "-o", str(aiff), "We agreed to ship the beta on Friday."], check=True
    )
    data, rate = soundfile.read(aiff, dtype="float32")
    samples = soxr.resample(data, rate, 16_000).astype(np.float32)
    text = WhisperTranscriber(manager).transcribe(samples, language="en").text.lower()
    for word in ("ship", "beta", "friday"):
        assert word in text
