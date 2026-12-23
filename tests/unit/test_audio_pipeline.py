"""Source pipeline driven step by step with a fake clock."""

from __future__ import annotations

import numpy as np
import pytest

from stenivo.audio.clock import MeetingClock
from stenivo.audio.pipeline import ActivityTracker, PipelineConfig, SourcePipeline
from stenivo.audio.segmenter import SegmenterConfig
from stenivo.audio.types import (
    AudioEvent,
    LevelEvent,
    PartialEvent,
    SourceState,
    StatusEvent,
    Utterance,
    UtteranceEvent,
    WarningEvent,
)
from stenivo.domain.enums import AudioSource
from tests.audio_fakes import FakeTime, ScriptedSource, silence, tone

CFG = PipelineConfig(
    segmenter=SegmenterConfig(silence_seconds=1.0, min_utterance_seconds=0.5, preroll_seconds=0),
    echo_gate_seconds=0.5,
    no_audio_warning_seconds=20,
    audio_lost_warning_seconds=90,
    device_lost_after_seconds=2,
    retry_interval_seconds=2,
    mic_silence_permission_seconds=2,
)


class Harness:
    def __init__(self, kind: AudioSource = AudioSource.MIC, **kwargs: object) -> None:
        self.time = FakeTime()
        self.clock = MeetingClock(self.time)
        self.clock.start()
        self.source = ScriptedSource(kind, self.time)
        self.events: list[AudioEvent] = []
        self.audio: list[int] = []
        self.pipeline = SourcePipeline(
            self.source,
            self.clock,
            self.events.append,
            kwargs.pop("config", CFG),  # type: ignore[arg-type]
            time_fn=self.time,
            on_audio=lambda _kind, samples: self.audio.append(len(samples)),
            **kwargs,  # type: ignore[arg-type]
        )

    def run(self, steps: int | None = None) -> None:
        if steps is not None:
            for _ in range(steps):
                self.pipeline.step(0.1)
            return
        while self.source.pending:
            self.pipeline.step(0.1)

    def utterances(self) -> list[Utterance]:
        return [e.utterance for e in self.events if isinstance(e, UtteranceEvent)]

    def states(self) -> list[SourceState]:
        return [e.state for e in self.events if isinstance(e, StatusEvent)]

    def warnings(self) -> list[tuple[str, bool]]:
        return [(e.code, e.active) for e in self.events if isinstance(e, WarningEvent)]


def test_emits_utterances_levels_and_audio() -> None:
    h = Harness()
    h.source.push(np.concatenate([silence(1.0), tone(2.0), silence(1.2)]))
    h.run()
    [utt] = h.utterances()
    assert utt.start_ms == pytest.approx(1000, abs=70)
    assert utt.end_ms == pytest.approx(3000, abs=70)
    assert h.states() == [SourceState.ACTIVE]
    levels = [e for e in h.events if isinstance(e, LevelEvent)]
    assert 30 <= len(levels) <= 45  # ~10 per second over 4.2 s
    assert max(e.level for e in levels) > 0.5
    assert sum(h.audio) == pytest.approx(4.2 * 16_000, abs=1024)


def test_echo_gate_drops_mic_audio_while_system_speaks() -> None:
    system = ActivityTracker()
    h = Harness(peer_activity=system)
    h.source.push(np.concatenate([tone(2.0), silence(1.2)]))
    # Keep the system side "talking" for the whole mic utterance.
    while h.source.pending:
        system.mark(h.time())
        h.pipeline.step(0.1)
    assert h.utterances() == []


def test_echo_gate_disabled_with_zero_seconds() -> None:
    system = ActivityTracker()
    config = PipelineConfig(segmenter=CFG.segmenter, echo_gate_seconds=0)
    h = Harness(peer_activity=system, config=config)
    h.source.push(np.concatenate([tone(2.0), silence(1.2)]))
    while h.source.pending:
        system.mark(h.time())
        h.pipeline.step(0.1)
    assert len(h.utterances()) == 1


def test_pause_flushes_drops_audio_and_resumes_on_meeting_clock() -> None:
    h = Harness()
    h.source.push(tone(1.0))
    h.run()
    h.clock.pause()
    h.pipeline.pause()
    h.source.push(tone(5.0))  # spoken while paused: must be ignored
    h.run()
    assert [u.duration_ms for u in h.utterances()] == [pytest.approx(1000, abs=70)]
    h.clock.resume()
    h.pipeline.resume()
    h.source.push(np.concatenate([tone(1.0), silence(1.2)]))
    h.run()
    first, second = h.utterances()
    # Paused time is excluded: speech resumes right after the first second.
    assert second.start_ms == pytest.approx(first.end_ms, abs=150)
    assert h.states() == [SourceState.ACTIVE, SourceState.PAUSED, SourceState.ACTIVE]
    assert sum(h.audio) == pytest.approx(2 * 16_000 + 1.2 * 16_000, abs=2048)


def test_device_loss_flushes_retries_and_recovers() -> None:
    h = Harness()
    h.source.push(tone(1.0)).gap(3.0)
    h.source.restart_failures = 1
    h.run()
    assert len(h.utterances()) == 1  # speech before the outage is kept
    assert h.states()[-1] is SourceState.LOST
    assert ("device_lost", True) in h.warnings()

    h.source.gap(3.1)  # retry at +4 s fails, retry at +6 s succeeds
    h.run()
    assert h.source.restarts == 1
    assert h.states()[-1] is SourceState.ACTIVE
    assert h.warnings()[-1] == ("device_lost", False)

    # After recovery, timestamps continue on the meeting clock (no overlap).
    h.source.push(np.concatenate([tone(1.0), silence(1.2)]))
    h.run()
    assert h.utterances()[-1].start_ms >= 6500


def test_system_audio_watchdog() -> None:
    h = Harness(AudioSource.SYSTEM)
    h.source.push(silence(21.0))
    h.run()
    assert h.warnings() == [("no_system_audio", True)]
    h.source.push(tone(1.0))
    h.run()
    assert h.warnings()[-1] == ("no_system_audio", False)
    h.source.push(silence(91.0))
    h.run()
    assert h.warnings()[-1] == ("system_audio_lost", True)


def test_watchdog_ignores_paused_time() -> None:
    h = Harness(AudioSource.SYSTEM)
    h.clock.pause()
    h.pipeline.pause()
    h.source.push(silence(60.0))
    h.run()
    assert h.warnings() == []


def test_mic_watchdog_does_not_apply() -> None:
    h = Harness(AudioSource.MIC)
    h.source.push(silence(30.0, level=0.001))
    h.run()
    assert h.warnings() == []


def test_digital_silence_on_mic_suggests_permission_problem() -> None:
    h = Harness()
    h.source.push(silence(2.5))
    h.run()
    assert h.warnings() == [("mic_permission", True)]
    h.source.push(silence(0.5, level=0.001))
    h.run()
    assert h.warnings()[-1] == ("mic_permission", False)


def test_stop_drains_queue_and_flushes_last_utterance() -> None:
    h = Harness()
    h.source.push(tone(1.5))
    h.pipeline.request_stop()
    assert h.pipeline.step(0.1) is False
    [utt] = h.utterances()
    assert utt.duration_ms == pytest.approx(1500, abs=70)
    assert h.states()[-1] is SourceState.STOPPED


def test_overruns_raise_a_warning_once_per_increase() -> None:
    h = Harness()
    h.source.push(silence(0.2, level=0.001))
    h.run(1)
    h.source.overruns = 3
    h.run(2)
    h.source.overruns = 5
    h.run(1)
    assert [w for w in h.warnings() if w[0] == "overrun"] == [("overrun", True)] * 2


def test_partial_speech_is_shared_at_the_interim_interval() -> None:
    config = PipelineConfig(
        segmenter=CFG.segmenter, partial_interval_seconds=0.5, partial_max_seconds=2.0
    )
    h = Harness(config=config)
    h.source.push(np.concatenate([tone(3.0), silence(1.2)]))
    h.run()
    partials = [e.utterance for e in h.events if isinstance(e, PartialEvent)]
    durations = [p.duration_ms for p in partials]
    assert 3 <= len(partials) <= 5  # every ~0.5 s, stopping once speech exceeds 2 s
    assert durations == sorted(durations)
    assert max(durations) <= 2000
    assert all(p.start_ms == partials[0].start_ms for p in partials)
    assert len(h.utterances()) == 1


def test_partials_off_by_default() -> None:
    h = Harness()
    h.source.push(np.concatenate([tone(3.0), silence(1.2)]))
    h.run()
    assert not any(isinstance(e, PartialEvent) for e in h.events)


def test_system_watchdog_uses_the_sources_help_and_permission_warning() -> None:
    h = Harness(AudioSource.SYSTEM)
    h.source.routing_help = "Check the meeting app."  # type: ignore[attr-defined]
    h.source.permission_help = "Allow Stenivo."  # type: ignore[attr-defined]
    h.source.permission_suspect = True  # type: ignore[attr-defined]
    h.source.push(silence(21.0))
    h.run()
    messages = {e.code: e.message for e in h.events if isinstance(e, WarningEvent)}
    assert messages["system_audio_permission"] == "Allow Stenivo."
    assert messages["no_system_audio"].endswith("Check the meeting app.")

    h.source.permission_suspect = False  # type: ignore[attr-defined]
    h.source.push(tone(1.0))
    h.run()
    assert ("system_audio_permission", False) in h.warnings()


def test_an_unheard_app_replaces_the_generic_silence_warning() -> None:
    h = Harness(AudioSource.SYSTEM)
    h.source.push(silence(21.0))
    h.run()
    assert ("no_system_audio", True) in h.warnings()

    h.source.app_alert = "Not hearing Zoom."  # type: ignore[attr-defined]
    h.source.push(silence(1.0))
    h.run()
    assert h.warnings()[-2:] == [("app_not_heard", True), ("no_system_audio", False)]

    h.source.app_alert = "Zoom has quit."  # type: ignore[attr-defined]
    h.source.push(silence(1.0))
    h.run()
    assert h.warnings()[-2:] == [("app_not_heard", False), ("app_not_heard", True)]

    h.source.app_alert = None  # type: ignore[attr-defined]
    h.source.push(tone(1.0))
    h.run()
    assert h.warnings()[-1] == ("app_not_heard", False)
