"""Voice separation with the pitch-based fake embedder, and the voice model files."""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

import numpy as np
import pytest

from stenivo.audio.types import SAMPLE_RATE, Samples, Utterance, UtteranceEvent
from stenivo.domain.enums import AudioSource, RecordingMode
from stenivo.transcription.base import (
    ModelNotReadyError,
    ResultSegment,
    TranscriptEvent,
    TranscriptFinal,
    TranscriptionResult,
    Word,
)
from stenivo.transcription.fake import FakeTranscriber
from stenivo.transcription.service import TranscriptionService
from stenivo.transcription.speakers import (
    MODEL_FILE,
    SpeakerModelManager,
    SpeakerSeparator,
    ToneEmbedder,
)


def tone(hz: float, seconds: float) -> Samples:
    t = np.arange(round(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (0.3 * np.sin(2 * np.pi * hz * t)).astype(np.float32)


def silence(seconds: float) -> Samples:
    return np.zeros(round(seconds * SAMPLE_RATE), dtype=np.float32)


def words_result(audio: Samples, count: int) -> TranscriptionResult:
    """What FakeTranscriber returns with word timings: words spread evenly."""
    text = " ".join(f"w{i}" for i in range(count))
    fake = FakeTranscriber(text_fn=lambda _: text)
    return fake.transcribe(audio, language="en", word_timestamps=True)


# --------------------------------------------------------------- separator


def test_a_line_with_two_voices_is_split_where_the_voice_changes() -> None:
    audio = np.concatenate([tone(200, 2.0), silence(0.4), tone(600, 2.0)])
    separator = SpeakerSeparator(ToneEmbedder(), threshold=0.5)
    turns = separator.split(audio, words_result(audio, 22))
    assert [t.label for t in turns] == ["Speaker 1", "Speaker 2"]
    assert 1.6 < turns[0].end_s < 2.8
    assert turns[0].text.startswith("w0")
    assert turns[1].text.endswith("w21")
    assert len((turns[0].text + " " + turns[1].text).split()) == 22  # no word lost


def test_voices_keep_their_labels_across_lines() -> None:
    separator = SpeakerSeparator(ToneEmbedder(), threshold=0.5)
    labels = []
    for hz in (200, 600, 200, 600):
        audio = tone(hz, 1.5)
        labels += [t.label for t in separator.split(audio, words_result(audio, 4))]
    assert labels == ["Speaker 1", "Speaker 2", "Speaker 1", "Speaker 2"]
    assert separator.speakers == 2


def test_a_voice_heard_only_briefly_is_folded_in_at_the_end() -> None:
    separator = SpeakerSeparator(ToneEmbedder(), threshold=0.5)
    for segment_id, (hz, seconds) in enumerate(((200, 4.0), (600, 1.5), (200, 4.0))):
        audio = tone(hz, seconds)
        for turn in separator.split(audio, words_result(audio, 3)):
            separator.bind(turn.refs, segment_id)
    assert set(separator.final_labels().values()) == {"Speaker 1"}


def test_final_labels_follow_the_segments_and_forget_drops_voiceprints() -> None:
    separator = SpeakerSeparator(ToneEmbedder(), threshold=0.5)
    for segment_id, hz in enumerate((200, 600, 200, 600)):
        audio = tone(hz, 2.0)  # each voice heard for 4 s in all
        (turn,) = separator.split(audio, words_result(audio, 3))
        separator.bind(turn.refs, segment_id)
    assert separator.final_labels() == {
        0: "Speaker 1",
        1: "Speaker 2",
        2: "Speaker 1",
        3: "Speaker 2",
    }
    separator.forget()
    assert separator.final_labels() == {}
    assert separator.speakers == 0


def test_labels_continue_after_earlier_speakers() -> None:
    separator = SpeakerSeparator(ToneEmbedder(), first_index=2)
    audio = tone(300, 1.5)
    assert [t.label for t in separator.split(audio, words_result(audio, 2))] == ["Speaker 3"]


def test_words_timed_past_the_audio_are_kept() -> None:
    audio = tone(200, 1.5)
    words = (Word(0.0, 0.7, " one"), Word(0.7, 1.6, " two"), Word(1.6, 1.9, " three"))
    result = TranscriptionResult(segments=[ResultSegment(0.0, 1.9, "one two three", words=words)])
    (turn,) = SpeakerSeparator(ToneEmbedder()).split(audio, result)
    assert turn.text == "one two three"


def test_a_line_without_words_uses_whole_segments() -> None:
    audio = tone(200, 1.5)
    result = TranscriptionResult(segments=[ResultSegment(0.0, 1.5, " hello there")])
    (turn,) = SpeakerSeparator(ToneEmbedder()).split(audio, result)
    assert turn.text == "hello there"


# ------------------------------------------------------------------- model


def fake_download(payload: bytes):  # type: ignore[no-untyped-def]
    def download(url: str, target: Path) -> None:
        assert url.startswith("https://github.com/k2-fsa/sherpa-onnx/releases/download/")
        target.write_bytes(payload)

    return download


def test_model_download_is_verified_before_it_is_kept(tmp_path: Path) -> None:
    manager = SpeakerModelManager(
        tmp_path, download=fake_download(b"tampered"), sha256=hashlib.sha256(b"real").hexdigest()
    )
    assert manager.status().state == "missing"
    with pytest.raises(ModelNotReadyError):
        manager.prepare()
    assert manager.status().state == "error"
    assert not manager.path.exists()
    assert list(manager.models_dir.iterdir()) == []  # no partial file left


def test_model_download_then_load(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = SpeakerModelManager(
        tmp_path, download=fake_download(b"real"), sha256=hashlib.sha256(b"real").hexdigest()
    )
    monkeypatch.setattr(manager, "_load", lambda: object())
    assert manager.load_if_downloaded() is False  # never downloads by itself
    manager.prepare()
    assert manager.path.name == MODEL_FILE
    assert manager.path.read_bytes() == b"real"
    assert manager.status().state == "ready"
    assert manager.models_dir.stat().st_mode & 0o777 == 0o700


# ----------------------------------------------------------------- service


class Store:
    def __init__(self) -> None:
        self.rows: list[dict[str, object]] = []

    async def add_segment(self, meeting_id: str, **fields: object) -> int:
        self.rows.append(fields)
        return len(self.rows)

    async def add_gap(self, meeting_id: str, **fields: object) -> int:
        return await self.add_segment(meeting_id, **fields)


async def run_service(
    mode: RecordingMode, audio: Samples, separator: SpeakerSeparator
) -> tuple[Store, list[TranscriptFinal], FakeTranscriber]:
    store = Store()
    finals: list[TranscriptFinal] = []
    transcriber = FakeTranscriber(text_fn=lambda s: " ".join(["word"] * 20))

    async def publish(event: TranscriptEvent) -> None:
        if isinstance(event, TranscriptFinal):
            assert len(store.rows) >= event.segment_id  # saved before published
            finals.append(event)

    service = TranscriptionService("m1", mode, transcriber, store, publish, speakers=separator)
    await service.start()
    service.submit(
        UtteranceEvent(Utterance(AudioSource.MIC, 10_000, 10_000 + len(audio) // 16, audio))
    )
    await asyncio.sleep(0.05)
    await service.drain()
    return store, finals, transcriber


async def test_in_person_lines_are_saved_per_speaker() -> None:
    audio = np.concatenate([tone(200, 3.5), silence(0.4), tone(600, 3.5)])
    separator = SpeakerSeparator(ToneEmbedder(), threshold=0.5)
    _store, finals, _ = await run_service(RecordingMode.IN_PERSON, audio, separator)
    assert [f.speaker_label for f in finals] == ["Speaker 1", "Speaker 2"]
    assert finals[0].start_ms == 10_000
    assert finals[1].end_ms == 10_000 + 7400
    assert finals[0].end_ms <= finals[1].start_ms
    assert separator.final_labels() == {1: "Speaker 1", 2: "Speaker 2"}


async def test_virtual_meetings_ignore_the_separator() -> None:
    audio = np.concatenate([tone(200, 2.0), tone(600, 2.0)])
    _store, finals, _ = await run_service(
        RecordingMode.VIRTUAL, audio, SpeakerSeparator(ToneEmbedder())
    )
    assert [f.speaker_label for f in finals] == ["Me"]


async def test_a_separation_failure_keeps_the_line_unlabelled() -> None:
    class Broken(ToneEmbedder):
        def embed(self, samples: Samples) -> np.ndarray:  # type: ignore[override]
            raise RuntimeError("boom")

    audio = tone(200, 2.0)
    _, finals, _ = await run_service(RecordingMode.IN_PERSON, audio, SpeakerSeparator(Broken()))
    assert [f.speaker_label for f in finals] == ["Speaker"]
    assert finals[0].text == " ".join(["word"] * 20)
