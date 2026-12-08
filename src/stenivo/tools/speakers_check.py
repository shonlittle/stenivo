"""Measure voice separation on a synthetic two-person conversation.

Builds a conversation with macOS ``say`` (two voices taking turns, gaps of
0.4-1.5 s, so some turns merge into one line at the 1.2 s silence limit),
runs it through the real segmenter, Whisper and the voice model via the
transcription service, and scores the result against the known turns:

- words labelled with the right speaker (after matching labels to voices),
  live and after the end-of-meeting re-cluster;
- turn changes split into separate lines.

Uses only models already downloaded (never downloads). Synthetic speech only.

    uv run stenivo-speakers-check
    uv run stenivo-speakers-check --voices "Samantha,Junior" --rounds 3
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import random
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from stenivo.audio.segmenter import UtteranceSegmenter
from stenivo.audio.sources import load_samples
from stenivo.audio.types import SAMPLE_RATE, Samples, UtteranceEvent
from stenivo.config import Settings
from stenivo.domain.enums import AudioSource, RecordingMode
from stenivo.domain.speakers import DEFAULT_THRESHOLD
from stenivo.transcription.base import TranscriptEvent
from stenivo.transcription.service import TranscriptionService
from stenivo.transcription.speakers import SpeakerModelManager, SpeakerSeparator
from stenivo.transcription.whisper import WhisperModelManager, WhisperTranscriber

# An invented conversation (no real meeting content).
SCRIPT = [
    "So what would you like for Christmas this year?",
    "A bike.",
    "A red one with a bell and a basket on the front, please.",
    "Okay, anything else?",
    "Maybe some books about dragons.",
    "Which kind of dragons?",
    "The ones that are friendly and live in the mountains.",
    "That sounds lovely.",
    "And a puzzle with a thousand pieces!",
    "A thousand? That will take us all winter.",
    "We can do it together after dinner.",
    "Deal.",
    "Where should we put the tree?",
    "Next to the window, so everyone outside can see the lights.",
]


@dataclass(frozen=True)
class TruthTurn:
    start_s: float
    end_s: float
    speaker: int


@dataclass
class Line:
    segment_id: int
    start_s: float
    end_s: float
    label: str
    words: int


def make_conversation(
    voices: list[str], rounds: int, seed: int, folder: Path
) -> tuple[Samples, list[TruthTurn]]:
    rng = random.Random(seed)  # noqa: S311 - reproducible test gaps, not security
    parts: list[Samples] = [np.zeros(SAMPLE_RATE // 2, dtype=np.float32)]
    turns: list[TruthTurn] = []
    at = 0.5
    for index, text in enumerate(SCRIPT * rounds):
        speaker = index % len(voices)
        aiff = folder / "line.aiff"
        subprocess.run(  # noqa: S603 - fixed executable, our own text
            ["/usr/bin/say", "-v", voices[speaker], "-o", str(aiff), text], check=True
        )
        audio = load_samples(aiff) * 0.6
        gap = np.zeros(round(rng.uniform(0.4, 1.5) * SAMPLE_RATE), dtype=np.float32)
        turns.append(TruthTurn(at, at + len(audio) / SAMPLE_RATE, speaker))
        parts += [audio, gap]
        at += (len(audio) + len(gap)) / SAMPLE_RATE
    return np.concatenate(parts).astype(np.float32), turns


class MemoryStore:
    def __init__(self) -> None:
        self.lines: list[Line] = []

    async def add_segment(
        self,
        meeting_id: str,
        *,
        source: str,
        speaker_label: str,
        start_ms: int,
        end_ms: int,
        text: str,
        provider: str,
        confidence: float | None = None,
    ) -> int:
        self.lines.append(
            Line(len(self.lines), start_ms / 1000, end_ms / 1000, speaker_label, len(text.split()))
        )
        return len(self.lines) - 1

    async def add_gap(
        self, meeting_id: str, *, source: str, speaker_label: str, start_ms: int, end_ms: int
    ) -> int:
        return -1


def truth_speaker(line: Line, turns: list[TruthTurn]) -> dict[int, float]:
    overlap: dict[int, float] = {}
    for t in turns:
        o = min(line.end_s, t.end_s) - max(line.start_s, t.start_s)
        if o > 0:
            overlap[t.speaker] = overlap.get(t.speaker, 0.0) + o
    return overlap


def word_accuracy(lines: list[Line], labels: dict[int, str], turns: list[TruthTurn]) -> float:
    """Share of words whose line is labelled with the voice speaking most of it,
    under the best one-to-one matching of labels to voices."""
    names = sorted(set(labels.values()))
    speakers = sorted({t.speaker for t in turns})
    best = 0.0
    total = sum(line.words for line in lines) or 1
    for perm in itertools.permutations(names, min(len(names), len(speakers))):
        mapping = dict(zip(perm, speakers, strict=False))
        right = 0.0
        for line in lines:
            overlap = truth_speaker(line, turns)
            if not overlap:
                continue
            share = overlap.get(mapping.get(labels[line.segment_id], -1), 0.0)
            right += line.words * share / sum(overlap.values())
        best = max(best, right / total)
    return best


def split_rate(lines: list[Line], turns: list[TruthTurn]) -> tuple[int, int]:
    """Turn changes whose two sides ended up in different lines."""

    def line_at(t: float) -> int | None:
        hits = [x.segment_id for x in lines if x.start_s - 0.3 <= t <= x.end_s + 0.3]
        return hits[0] if len(hits) == 1 else None

    changes = split = 0
    for a, b in itertools.pairwise(turns):
        if a.speaker == b.speaker:
            continue
        changes += 1
        before, after = line_at(a.end_s - 0.3), line_at(b.start_s + 0.3)
        if before is None or after is None or before != after:
            split += 1
    return split, changes


@dataclass(frozen=True)
class Report:
    turns: int
    seconds: float
    lines: int
    live_speakers: int
    final_speakers: int
    live_accuracy: float
    final_accuracy: float
    split: int
    changes: int


async def measure(
    whisper: WhisperModelManager,
    voices: SpeakerModelManager,
    names: list[str],
    *,
    rounds: int = 2,
    seed: int = 7,
    threshold: float = DEFAULT_THRESHOLD,
    expected: int | None = None,
    beam_size: int = 5,
) -> Report:
    """Run the conversation through the real pipeline (models already loaded)."""
    with tempfile.TemporaryDirectory() as tmp:
        audio, turns = make_conversation(names, rounds, seed, Path(tmp))

    store = MemoryStore()
    separator = SpeakerSeparator(voices.embedder(), threshold=threshold, max_speakers=expected)

    async def publish(event: TranscriptEvent) -> None:
        return None

    service = TranscriptionService(
        "check",
        RecordingMode.IN_PERSON,
        WhisperTranscriber(whisper, beam_size=beam_size),
        store,
        publish,
        speakers=separator,
    )
    await service.start()
    segmenter = UtteranceSegmenter(AudioSource.MIC)
    chunk = SAMPLE_RATE // 10
    for offset in range(0, len(audio), chunk):
        utterance = segmenter.feed(audio[offset : offset + chunk], offset)
        if utterance is not None:
            service.submit(UtteranceEvent(utterance))
    if (last := segmenter.flush()) is not None:
        service.submit(UtteranceEvent(last))
    await service.drain()

    live = {line.segment_id: line.label for line in store.lines}
    final = {**live, **separator.final_labels()}
    split, changes = split_rate(store.lines, turns)
    return Report(
        turns=len(turns),
        seconds=len(audio) / SAMPLE_RATE,
        lines=len(store.lines),
        live_speakers=len(set(live.values())),
        final_speakers=len(set(final.values())),
        live_accuracy=word_accuracy(store.lines, live, turns),
        final_accuracy=word_accuracy(store.lines, final, turns),
        split=split,
        changes=changes,
    )


async def run(args: argparse.Namespace) -> int:
    env = Settings()
    voices = SpeakerModelManager(env.data_dir / "models")
    whisper = WhisperModelManager(
        env.data_dir / "models", args.model, threads=env.whisper_threads, device=env.whisper_device
    )
    if not await asyncio.to_thread(voices.load_if_downloaded):
        print("The voice model isn't downloaded: get it in Settings > Transcription.")
        return 2
    if not await asyncio.to_thread(whisper.load_if_downloaded):
        print(f"The Whisper {args.model} model isn't downloaded.")
        return 2
    r = await measure(
        whisper,
        voices,
        args.voices.split(","),
        rounds=args.rounds,
        seed=args.seed,
        threshold=args.threshold,
        expected=args.expected,
        beam_size=env.whisper_beam_size,
    )
    print(f"Conversation: {r.turns} turns, {r.seconds:.0f} s, {args.voices}")
    print(f"Lines saved: {r.lines}; speakers live {r.live_speakers}, final {r.final_speakers}")
    print(f"Words with the right speaker: live {r.live_accuracy:.0%}, final {r.final_accuracy:.0%}")
    print(
        f"Turn changes split into separate lines: {r.split}/{r.changes} "
        f"({r.split / max(r.changes, 1):.0%})"
    )
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Measure voice separation on a synthetic conversation."
    )
    parser.add_argument("--voices", default="Daniel,Samantha", help="two or more `say` voices")
    parser.add_argument("--rounds", type=int, default=2, help="times through the script")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--model", default="small", help="Whisper model (already downloaded)")
    parser.add_argument("--threshold", type=float, default=Settings().speaker_threshold)
    parser.add_argument("--expected", type=int, default=None, help="how many people, if known")
    sys.exit(asyncio.run(run(parser.parse_args())))
