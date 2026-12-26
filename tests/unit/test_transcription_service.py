"""Transcription service with a fake transcriber and an in-memory store."""

from __future__ import annotations

import asyncio
import threading

import numpy as np
import pytest

from stenivo.audio.types import PartialEvent, Utterance, UtteranceEvent, ms_to_samples
from stenivo.domain.enums import AudioSource, RecordingMode
from stenivo.transcription.base import (
    ResultSegment,
    TranscriptEvent,
    TranscriptFinal,
    TranscriptGap,
    TranscriptInterim,
    TranscriptionResult,
    TranscriptionStatus,
)
from stenivo.transcription.fake import FakeTranscriber
from stenivo.transcription.service import (
    TranscriptionConfig,
    TranscriptionService,
    speaker_label,
)


class Store:
    def __init__(self) -> None:
        self.rows: list[dict[str, object]] = []

    async def add_segment(self, meeting_id: str, **fields: object) -> int:
        self.rows.append({"meeting_id": meeting_id, **fields})
        return len(self.rows)

    async def add_gap(self, meeting_id: str, **fields: object) -> int:
        return await self.add_segment(meeting_id, text="[gap]", provider="gap", **fields)


class Harness:
    def __init__(
        self,
        transcriber: FakeTranscriber | None = None,
        mode: RecordingMode = RecordingMode.VIRTUAL,
        **config: float,
    ) -> None:
        self.store = Store()
        self.events: list[TranscriptEvent] = []
        self.sleeps: list[float] = []
        self.transcriber = transcriber or FakeTranscriber()

        async def publish(event: TranscriptEvent) -> None:
            if isinstance(event, TranscriptFinal):
                # Persist-before-publish: the row must already exist.
                assert len(self.store.rows) >= event.segment_id
            self.events.append(event)

        async def fake_sleep(seconds: float) -> None:
            self.sleeps.append(seconds)
            await asyncio.sleep(0)

        self.service = TranscriptionService(
            "m1",
            mode,
            self.transcriber,
            self.store,
            publish,
            TranscriptionConfig(**config),  # type: ignore[arg-type]
            sleep=fake_sleep,
        )

    def finals(self) -> list[TranscriptFinal]:
        return [e for e in self.events if isinstance(e, TranscriptFinal)]

    def of(self, kind: type) -> list[TranscriptEvent]:
        return [e for e in self.events if isinstance(e, kind)]


def utt(source: AudioSource, start_ms: int, end_ms: int) -> Utterance:
    n = ms_to_samples(end_ms) - ms_to_samples(start_ms)
    return Utterance(source, start_ms, end_ms, np.full(n, 0.1, dtype=np.float32))


async def settle() -> None:
    for _ in range(50):
        await asyncio.sleep(0.005)


@pytest.mark.parametrize(
    ("mode", "source", "label"),
    [
        (RecordingMode.VIRTUAL, AudioSource.MIC, "Me"),
        (RecordingMode.VIRTUAL, AudioSource.SYSTEM, "Others"),
        (RecordingMode.IN_PERSON, AudioSource.MIC, "Speaker"),
        (RecordingMode.SYSTEM_ONLY, AudioSource.SYSTEM, "Speaker"),
    ],
)
def test_speaker_labels_are_generic(mode: RecordingMode, source: AudioSource, label: str) -> None:
    assert speaker_label(mode, source) == label


async def test_final_is_saved_then_published_with_labels_and_timing() -> None:
    h = Harness()
    await h.service.start()
    h.service.submit(UtteranceEvent(utt(AudioSource.SYSTEM, 1000, 2500)))
    await h.service.drain()
    [final] = h.finals()
    assert final.text == "speech 1.5s"
    assert final.speaker_label == "Others"
    assert (final.start_ms, final.end_ms) == (1000, 2500)
    assert h.store.rows[0]["provider"] == "fake"
    assert h.store.rows[0]["source"] == "system"


async def test_system_audio_is_transcribed_first() -> None:
    gate = threading.Event()
    order: list[int] = []

    def text_fn(samples: np.ndarray) -> str:
        gate.wait(2)
        order.append(len(samples))
        return "x"

    h = Harness(FakeTranscriber(text_fn=text_fn))
    await h.service.start()
    h.service.submit(UtteranceEvent(utt(AudioSource.MIC, 0, 1000)))  # occupies the worker
    await settle()
    h.service.submit(UtteranceEvent(utt(AudioSource.MIC, 1000, 3000)))
    h.service.submit(UtteranceEvent(utt(AudioSource.SYSTEM, 1500, 4500)))
    gate.set()
    await h.service.drain()
    assert order == [ms_to_samples(1000), ms_to_samples(3000), ms_to_samples(2000)]


async def test_interim_text_and_stale_interims_are_skipped() -> None:
    h = Harness()
    await h.service.start()
    h.service.submit(PartialEvent(utt(AudioSource.MIC, 0, 1500)))
    await settle()
    [interim] = h.of(TranscriptInterim)
    assert isinstance(interim, TranscriptInterim)
    assert interim.text == "speech 1.5s"

    h.service.submit(UtteranceEvent(utt(AudioSource.MIC, 0, 2000)))
    await settle()
    # A late partial for the utterance that is already final must be ignored.
    h.service.submit(PartialEvent(utt(AudioSource.MIC, 0, 1800)))
    await h.service.drain()
    assert len(h.of(TranscriptInterim)) == 1
    assert len(h.finals()) == 1
    # Interims are marked so a provider can keep them fast; finals are not.
    assert h.transcriber.interim_flags == [True, False]


async def test_previous_text_is_given_as_context() -> None:
    h = Harness()
    await h.service.start()
    h.service.submit(UtteranceEvent(utt(AudioSource.MIC, 0, 1000)))
    h.service.submit(UtteranceEvent(utt(AudioSource.MIC, 2000, 3000)))
    await h.service.drain()
    prompts = [prompt for _, prompt in h.transcriber.calls]
    assert prompts == [None, "speech 1.0s"]


async def test_provider_failure_retries_with_backoff_and_recovers() -> None:
    h = Harness(FakeTranscriber(failures=3), retry_initial_seconds=1, retry_max_seconds=3)
    await h.service.start()
    h.service.submit(UtteranceEvent(utt(AudioSource.SYSTEM, 0, 1000)))
    await h.service.drain()
    assert h.sleeps == [1, 2, 3]
    statuses = [e for e in h.events if isinstance(e, TranscriptionStatus)]
    assert [s.state for s in statuses] == ["degraded", "degraded", "degraded", "ok"]
    assert len(h.finals()) == 1


async def test_backlog_overflow_records_gaps_for_the_oldest_audio() -> None:
    gate = threading.Event()
    h = Harness(
        FakeTranscriber(text_fn=lambda s: (gate.wait(2) and "x") or "x"), max_backlog_seconds=3
    )
    await h.service.start()
    h.service.submit(UtteranceEvent(utt(AudioSource.MIC, 0, 1000)))  # in flight
    await settle()
    for start in (1000, 3000, 5000):  # 2 s each: 6 s queued > 3 s allowed
        h.service.submit(UtteranceEvent(utt(AudioSource.MIC, start, start + 2000)))
    await settle()
    gate.set()
    await h.service.drain()
    gaps = h.of(TranscriptGap)
    assert [(g.start_ms, g.end_ms) for g in gaps if isinstance(g, TranscriptGap)] == [
        (1000, 3000),
        (3000, 5000),
    ]
    assert [f.start_ms for f in h.finals()] == [0, 5000]
    assert [r["provider"] for r in h.store.rows].count("gap") == 2


async def test_drain_gives_up_on_a_dead_provider_and_records_gaps() -> None:
    h = Harness(FakeTranscriber(failures=10_000), drain_timeout_seconds=0.2)
    await h.service.start()
    h.service.submit(UtteranceEvent(utt(AudioSource.SYSTEM, 0, 1000)))
    h.service.submit(UtteranceEvent(utt(AudioSource.MIC, 500, 1500)))
    await h.service.drain()
    gaps = [e for e in h.events if isinstance(e, TranscriptGap)]
    assert sorted(g.source for g in gaps) == ["mic", "system"]
    assert h.finals() == []


async def test_hallucinated_text_is_not_saved_and_clears_interim() -> None:
    def thanks(_samples: np.ndarray) -> str:
        return "Thank you."

    h = Harness(FakeTranscriber(text_fn=thanks))
    await h.service.start()
    h.service.submit(UtteranceEvent(utt(AudioSource.MIC, 0, 1200)))
    await h.service.drain()
    assert h.store.rows == []
    [cleared] = h.of(TranscriptInterim)
    assert isinstance(cleared, TranscriptInterim)
    assert cleared.text == ""


async def test_submit_is_safe_from_other_threads() -> None:
    h = Harness()
    await h.service.start()
    threads = [
        threading.Thread(
            target=h.service.submit,
            args=(UtteranceEvent(utt(AudioSource.MIC, i * 2000, i * 2000 + 1000)),),
        )
        for i in range(10)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    await settle()
    await h.service.drain()
    assert len(h.finals()) == 10


async def test_partials_are_not_transcribed_while_degraded() -> None:
    h = Harness(FakeTranscriber(failures=2))
    await h.service.start()
    h.service.submit(UtteranceEvent(utt(AudioSource.SYSTEM, 0, 1000)))
    h.service.submit(PartialEvent(utt(AudioSource.MIC, 0, 900)))
    await h.service.drain()
    assert h.of(TranscriptInterim) == []


def test_result_text_joins_segments() -> None:
    r = TranscriptionResult([ResultSegment(0, 1, " a "), ResultSegment(1, 2, "b")])
    assert r.text == "a b"


async def test_interims_use_a_bounded_share_of_the_worker() -> None:
    now = [0.0]

    class Slow(FakeTranscriber):
        def transcribe(
            self,
            samples,
            *,
            language,
            prompt=None,
            interim=False,
            word_timestamps=False,
            terms=(),
        ):  # type: ignore[no-untyped-def]
            now[0] += 1.0  # each call "takes" one second
            return super().transcribe(
                samples,
                language=language,
                prompt=prompt,
                interim=interim,
                word_timestamps=word_timestamps,
                terms=terms,
            )

    h = Harness(Slow(), interim_share=0.25)
    h.service._monotonic = lambda: now[0]  # pyright: ignore[reportPrivateUsage]
    await h.service.start()
    h.service.submit(PartialEvent(utt(AudioSource.MIC, 0, 2000)))
    await settle()
    assert len(h.of(TranscriptInterim)) == 1
    h.service.submit(PartialEvent(utt(AudioSource.MIC, 0, 3500)))
    await settle()
    assert len(h.of(TranscriptInterim)) == 1  # waits until t = 1 + 3 s
    # A final is never held back by the interim budget.
    h.service.submit(UtteranceEvent(utt(AudioSource.SYSTEM, 0, 1500)))
    await settle()
    assert len(h.finals()) == 1
    now[0] = 10.0
    h.service.submit(PartialEvent(utt(AudioSource.MIC, 0, 5000)))
    await settle()
    assert len(h.of(TranscriptInterim)) == 2
    await h.service.drain()
