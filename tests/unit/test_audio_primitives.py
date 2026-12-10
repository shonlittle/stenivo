"""Segmenter, levels and meeting clock."""

from __future__ import annotations

import itertools

import numpy as np
import pytest

from stenivo.audio.clock import MeetingClock
from stenivo.audio.levels import LevelMeter, dbfs, meter_level, rms
from stenivo.audio.segmenter import SegmenterConfig, UtteranceSegmenter
from stenivo.audio.types import SAMPLE_RATE, Utterance, ms_to_samples, samples_to_ms
from stenivo.domain.enums import AudioSource
from tests.audio_fakes import FakeTime, blocks, silence, tone

CFG = SegmenterConfig(
    silence_rms=0.01,
    silence_seconds=1.0,
    min_utterance_seconds=0.5,
    max_utterance_seconds=10.0,
    preroll_seconds=0.2,
)


def run(
    seg: UtteranceSegmenter, samples: np.ndarray, start: int = 0, **kw: bool
) -> list[Utterance]:
    out: list[Utterance] = []
    offset = start
    for block in blocks(samples):
        utt = seg.feed(block, offset, **kw)
        offset += len(block)
        if utt is not None:
            out.append(utt)
    return out


# ------------------------------------------------------------------ segmenter


def test_emits_one_utterance_per_pause_with_timestamps() -> None:
    seg = UtteranceSegmenter(AudioSource.MIC, CFG)
    audio = np.concatenate([silence(2.0), tone(1.5), silence(1.2), tone(1.0), silence(1.2)])
    first, second = run(seg, audio)
    # Speech starts at 2.0 s; pre-roll reaches back 0.2 s plus up to one block.
    assert 1700 <= first.start_ms <= 1800
    assert first.end_ms == pytest.approx(3500, abs=70)
    assert second.start_ms == pytest.approx(4500, abs=250)
    assert second.end_ms == pytest.approx(5700, abs=70)
    assert first.source is AudioSource.MIC
    assert len(first.samples) == ms_to_samples(first.end_ms) - ms_to_samples(first.start_ms)


def test_trailing_silence_is_trimmed() -> None:
    [utt] = run(UtteranceSegmenter(AudioSource.MIC, CFG), np.concatenate([tone(1.0), silence(1.2)]))
    assert utt.duration_ms == pytest.approx(1000, abs=70)


def test_short_blips_are_ignored() -> None:
    seg = UtteranceSegmenter(AudioSource.MIC, CFG)
    assert run(seg, np.concatenate([tone(0.2), silence(1.5)])) == []


def test_long_monologue_is_split_without_gaps() -> None:
    seg = UtteranceSegmenter(AudioSource.SYSTEM, CFG)
    parts = run(seg, tone(25.0))
    tail = seg.flush()
    assert tail is not None
    parts.append(tail)
    assert len(parts) == 3
    for earlier, later in itertools.pairwise(parts):
        assert later.start_ms == earlier.end_ms
    assert parts[-1].end_ms == pytest.approx(25_000, abs=70)


def test_force_silent_suppresses_speech() -> None:
    seg = UtteranceSegmenter(AudioSource.MIC, CFG)
    assert run(seg, tone(2.0), force_silent=True) == []
    assert seg.flush() is None


def test_flush_and_discard() -> None:
    seg = UtteranceSegmenter(AudioSource.MIC, CFG)
    run(seg, tone(1.0))
    assert seg.has_speech
    utt = seg.flush()
    assert utt is not None
    assert utt.duration_ms == pytest.approx(1000, abs=70)
    run(seg, tone(1.0))
    seg.discard()
    assert seg.flush() is None


def test_offset_places_utterance_on_meeting_clock() -> None:
    seg = UtteranceSegmenter(AudioSource.MIC, CFG)
    [utt] = run(seg, np.concatenate([tone(1.0), silence(1.2)]), start=ms_to_samples(60_000))
    assert utt.start_ms == 60_000


def test_quiet_noise_stays_silent() -> None:
    seg = UtteranceSegmenter(AudioSource.MIC, CFG)
    assert run(seg, silence(5.0, level=0.003)) == []


# --------------------------------------------------------------------- levels


def test_rms_and_dbfs() -> None:
    assert rms(np.zeros(10, dtype=np.float32)) == 0.0
    assert rms(np.array([], dtype=np.float32)) == 0.0
    assert rms(np.full(100, 0.5, dtype=np.float32)) == pytest.approx(0.5)
    assert dbfs(1.0) == pytest.approx(0.0)
    assert dbfs(0.0) == -60.0
    assert meter_level(1.0) == pytest.approx(1.0)
    assert meter_level(0.0) == 0.0
    assert 0.3 < meter_level(0.05) < 0.7  # normal speech sits mid-scale


def test_level_meter_throttles_and_holds_peak() -> None:
    meter = LevelMeter(interval_s=0.1, peak_decay_per_s=1.0)
    loud = tone(0.064, amplitude=0.5)
    quiet = silence(0.064)
    first = meter.update(loud, 0.0)
    assert first is not None
    assert meter.update(quiet, 0.05) is None  # throttled
    level, peak = meter.update(quiet, 0.11) or (None, None)
    assert level == 0.0
    assert peak is not None
    assert 0.5 < peak < first[1]  # decayed but still held


# ---------------------------------------------------------------------- clock


def test_clock_excludes_pauses_and_supports_offset() -> None:
    t = FakeTime()
    clock = MeetingClock(t, offset_ms=5_000)
    assert clock.ms() == 5_000
    clock.start()
    t.advance(10)
    clock.pause()
    t.advance(100)
    assert clock.paused
    assert clock.ms() == 15_000
    clock.resume()
    t.advance(2)
    assert clock.ms() == 17_000
    assert clock.samples() == 17 * SAMPLE_RATE


def test_clock_can_start_at_an_earlier_moment_and_place_past_moments() -> None:
    t = FakeTime()
    clock = MeetingClock(t, offset_ms=1_000)
    assert clock.seconds_at(t()) == 1.0  # not started: the offset
    opened = clock.now()
    t.advance(3)
    clock.start(at=opened)
    assert clock.ms() == 4_000
    assert clock.seconds_at(opened + 0.5) == 1.5
    assert clock.seconds_at(opened - 2) == 1.0  # before the start counts as the start
    assert clock.samples_at(opened + 2) == 3 * SAMPLE_RATE
    clock.pause()
    paused_at = t()
    t.advance(10)
    assert clock.seconds_at(paused_at + 5) == 4.0  # paused time doesn't count
    clock.resume()
    t.advance(1)
    assert clock.seconds_at(t()) == clock.seconds() == 5.0


def test_sample_ms_conversion() -> None:
    assert samples_to_ms(SAMPLE_RATE) == 1000
    assert ms_to_samples(250) == SAMPLE_RATE // 4


def test_looping_synthetic_source_never_loses_samples_at_the_seam() -> None:
    import numpy as np

    from stenivo.audio.sources import SyntheticSource
    from stenivo.domain.enums import AudioSource

    cycle = np.arange(16000 * 3 + 500, dtype=np.float32)  # not a whole number of blocks
    source = SyntheticSource(AudioSource.MIC, cycle=cycle)
    source._realtime = False  # pyright: ignore[reportPrivateUsage]
    blocks = [source.read(0) for _ in range(500)]
    samples = np.concatenate([b.samples for b in blocks if b is not None])
    assert all(b is not None and len(b.samples) == 1024 for b in blocks)
    assert np.array_equal(samples, np.resize(cycle, len(samples)))  # seamless loop


def test_a_long_line_ends_at_a_shorter_pause() -> None:
    """Quick back-and-forth: 0.6 s pauses never reach the 1.2 s limit."""
    cfg = SegmenterConfig(
        silence_seconds=1.2, soft_max_utterance_seconds=4.0, soft_silence_seconds=0.5
    )
    turns = [tone(1.5), silence(0.6)] * 6
    lines = run(UtteranceSegmenter(AudioSource.MIC, cfg), np.concatenate([*turns, silence(1.5)]))
    assert len(lines) == 2  # 3 turns (5.7 s) each
    for line in lines:  # each ends at the first short pause after 4 s of speech
        assert 4.0 <= line.duration_ms / 1000 <= 6.5


def test_short_pauses_inside_a_short_line_keep_it_whole() -> None:
    cfg = SegmenterConfig(
        silence_seconds=1.2, soft_max_utterance_seconds=6.0, soft_silence_seconds=0.5
    )
    audio = np.concatenate([tone(1.5), silence(0.6), tone(1.5), silence(1.5)])
    assert len(run(UtteranceSegmenter(AudioSource.MIC, cfg), audio)) == 1
