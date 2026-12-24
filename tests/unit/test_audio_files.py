"""Reading and levelling files to import (M24). All sound here is synthetic."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import av
import numpy as np
import pytest
import soundfile

from stenivo.audio.files import (
    AudioFileInfo,
    NoSpeechError,
    NotAudioError,
    TooLongError,
    UtteranceReader,
    inspect,
    read_blocks,
)
from stenivo.audio.types import SAMPLE_RATE, Samples, Utterance
from tests.audio_fakes import silence, tone


def talk(lines: int = 4, gain: float = 1.0, noise: float = 0.0) -> Samples:
    parts = [silence(0.5)]
    for i in range(lines):
        parts += [tone(2.0, 0.2, 220 + 60 * i), silence(1.6)]
    x = np.concatenate(parts) * gain
    if noise:
        x = x + noise * np.random.default_rng(1).standard_normal(len(x))
    return x.astype(np.float32)


def encode(
    path: Path,
    samples: Samples,
    codec: str,
    *,
    rate: int = 48_000,
    video: bool = False,
    created: str | None = None,
) -> Path:
    with av.open(str(path), "w") as out:
        if created:
            out.metadata["creation_time"] = created
        picture = None
        if video:
            picture = out.add_stream("mpeg4", rate=5)
            picture.width = picture.height = 64
            picture.pix_fmt = "yuv420p"
        sound = out.add_stream(codec, rate=rate, layout="stereo")
        if picture is not None:
            black = np.zeros((64, 64, 3), np.uint8)
            for _ in range(5):
                out.mux(picture.encode(av.VideoFrame.from_ndarray(black, format="rgb24")))
            out.mux(picture.encode(None))
        frame = av.AudioFrame.from_ndarray(samples.reshape(1, -1), format="flt", layout="mono")
        frame.sample_rate = SAMPLE_RATE
        convert = av.AudioResampler(
            format=sound.format.name,  # pyright: ignore
            layout="stereo",
            rate=rate,
            frame_size=sound.frame_size or 1024,  # pyright: ignore
        )
        for piece in [*convert.resample(frame), *convert.resample(None)]:
            out.mux(sound.encode(piece))  # pyright: ignore
        out.mux(sound.encode(None))  # pyright: ignore
    return path


def wav(path: Path, samples: Samples) -> Path:
    soundfile.write(path, samples, SAMPLE_RATE, subtype="FLOAT")
    return path


def lines_of(path: Path, info: AudioFileInfo) -> list[Utterance]:
    reader = UtteranceReader(path, gain=info.gain, silence_rms=info.silence_rms)
    found: list[Utterance] = []
    while (line := reader.next()) is not None:
        found.append(line)
    return found


@pytest.mark.parametrize(
    ("name", "codec", "video"),
    [
        ("a.m4a", "aac", False),
        ("a.mp3", "libmp3lame", False),
        ("a.wav", "pcm_s16le", False),
        ("a.aiff", "pcm_s16be", False),
        ("a.flac", "flac", False),
        ("a.opus", "libopus", False),
        ("v.mp4", "aac", True),
        ("v.mov", "aac", True),
    ],
)
def test_reads_every_kind_of_file(tmp_path: Path, name: str, codec: str, video: bool) -> None:
    samples = talk()
    path = encode(tmp_path / name, samples, codec, video=video)
    info = inspect(path)
    assert info.seconds == pytest.approx(len(samples) / SAMPLE_RATE, abs=0.1)
    assert not info.incomplete
    lines = lines_of(path, info)
    assert len(lines) == 4
    assert [round(line.start_ms / 1000, 1) for line in lines] == pytest.approx(
        [0.3, 3.9, 7.5, 11.1], abs=0.25
    )


def test_reads_ogg(tmp_path: Path) -> None:
    path = tmp_path / "a.ogg"
    soundfile.write(path, talk(), SAMPLE_RATE, format="OGG", subtype="VORBIS")
    assert len(lines_of(path, inspect(path))) == 4


def test_recording_date_comes_from_the_file(tmp_path: Path) -> None:
    path = encode(tmp_path / "a.m4a", talk(1), "aac", created="2026-12-01T09:30:00Z")
    assert inspect(path).recorded_at == datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
    before = datetime(2026, 11, 1, tzinfo=UTC)
    assert inspect(path, now=before).recorded_at is None  # can't be in the future
    unknown = encode(tmp_path / "b.m4a", talk(1), "aac", created="1970-01-01T00:00:00Z")
    assert inspect(unknown).recorded_at is None
    assert inspect(wav(tmp_path / "c.wav", talk(1))).recorded_at is None


@pytest.mark.parametrize("gain", [1.0, 0.1, 0.03, 0.01])
def test_quiet_recordings_give_the_same_lines(tmp_path: Path, gain: float) -> None:
    path = wav(tmp_path / "a.wav", talk(gain=gain))
    lines = lines_of(path, inspect(path))
    assert len(lines) == 4
    assert all(1.9 < line.duration_ms / 1000 < 2.5 for line in lines)
    assert 0.05 < float(np.sqrt(np.mean(lines[0].samples ** 2))) < 0.5


def test_steady_noise_does_not_glue_lines_together(tmp_path: Path) -> None:
    path = wav(tmp_path / "a.wav", talk(noise=0.02))
    assert len(lines_of(path, inspect(path))) == 4


def test_a_little_speech_in_a_long_silence_is_found(tmp_path: Path) -> None:
    path = wav(tmp_path / "a.wav", np.concatenate([silence(120), talk(1), silence(120)]))
    assert len(lines_of(path, inspect(path))) == 1


def test_silence_and_noise_are_refused(tmp_path: Path) -> None:
    with pytest.raises(NoSpeechError):
        inspect(wav(tmp_path / "a.wav", silence(5)))
    with pytest.raises(NoSpeechError):
        inspect(wav(tmp_path / "b.wav", silence(20, level=0.002)))


def test_unreadable_files_are_refused(tmp_path: Path) -> None:
    good = encode(tmp_path / "a.m4a", talk(), "aac").read_bytes()
    for name, data in {
        "cut.m4a": good[: len(good) // 2],
        "text.m4a": b"hello\n" * 500,
        "empty.wav": b"",
    }.items():
        (tmp_path / name).write_bytes(data)
        with pytest.raises(NotAudioError):
            inspect(tmp_path / name)


def test_a_video_without_sound_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "silent.mp4"
    with av.open(str(path), "w") as out:
        picture = out.add_stream("mpeg4", rate=5)
        picture.width = picture.height = 64
        picture.pix_fmt = "yuv420p"
        frame = av.VideoFrame.from_ndarray(np.zeros((64, 64, 3), np.uint8), format="rgb24")
        out.mux(picture.encode(frame))
        out.mux(picture.encode(None))
    with pytest.raises(NotAudioError):
        inspect(path)


def test_reads_on_after_a_damaged_part(tmp_path: Path) -> None:
    data = encode(tmp_path / "a.mp3", talk(8), "libmp3lame").read_bytes()
    middle = len(data) // 2
    damaged = tmp_path / "damaged.mp3"
    damaged.write_bytes(data[:middle] + bytes(3000) + data[middle + 3000 :])
    info = inspect(damaged)
    assert info.seconds > 0.95 * 29.3


def test_a_cut_off_file_says_it_is_incomplete(tmp_path: Path) -> None:
    data = encode(tmp_path / "a.mp3", talk(8), "libmp3lame").read_bytes()
    cut = tmp_path / "cut.mp3"
    cut.write_bytes(data[: len(data) // 2])
    info = inspect(cut)
    assert info.incomplete
    assert info.seconds == pytest.approx(14.6, abs=1)


def test_too_long_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("stenivo.audio.files.MAX_SECONDS", 3.0)
    with pytest.raises(TooLongError):
        inspect(wav(tmp_path / "a.wav", talk()))


def test_blocks_are_small_and_closing_early_is_safe(tmp_path: Path) -> None:
    path = wav(tmp_path / "a.wav", talk())
    assert max(len(b) for b in read_blocks(path)) == SAMPLE_RATE // 10
    reader = UtteranceReader(path, gain=1, silence_rms=0.01)
    assert reader.next() is not None
    reader.close()
    assert reader.next() is None
