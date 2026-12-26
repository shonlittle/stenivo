"""``uv run stenivo-transcribe-check``: try live transcription without the app.

Captures audio (or replays a file), transcribes it locally with Whisper and
prints interim and final lines with their latency. Nothing is saved and
nothing leaves the Mac. ``--prepare`` downloads the speech model first (the
only step that uses the network).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

from stenivo.audio.backend import SoundDeviceBackend
from stenivo.audio.devices import list_devices
from stenivo.audio.engine import (
    MODE_SOURCES,
    CaptureEngine,
    CaptureError,
    DeviceSelection,
    pipeline_config,
    validate_selection,
)
from stenivo.audio.sources import ArraySource, DeviceSource, Source
from stenivo.config import Settings, ensure_data_dirs
from stenivo.domain.enums import AudioSource, RecordingMode
from stenivo.domain.terms import clean_terms
from stenivo.transcription.base import (
    ModelNotReadyError,
    TranscriptEvent,
    TranscriptFinal,
    TranscriptGap,
    TranscriptInterim,
    TranscriptionStatus,
)
from stenivo.transcription.service import TranscriptionConfig, TranscriptionService
from stenivo.transcription.whisper import WhisperModelManager, WhisperTranscriber


class MemoryStore:
    def __init__(self) -> None:
        self.rows: list[str] = []

    async def add_segment(self, meeting_id: str, **fields: object) -> int:
        self.rows.append(str(fields["text"]))
        return len(self.rows)

    async def add_gap(self, meeting_id: str, **fields: object) -> int:
        self.rows.append("[gap]")
        return len(self.rows)


async def run(args: argparse.Namespace) -> int:
    settings = Settings()
    ensure_data_dirs(settings)
    manager = WhisperModelManager(
        settings.data_dir / "models", args.model or settings.whisper_model
    )
    started = time.monotonic()
    try:
        if args.prepare:
            print(f"Preparing the {manager.model_size} model (downloads once)…")
            await asyncio.to_thread(manager.prepare)
        elif not await asyncio.to_thread(manager.load_if_downloaded):
            print("The speech model is not downloaded. Re-run with --prepare.", file=sys.stderr)
            return 2
    except ModelNotReadyError as exc:
        print(f"Model error: {exc}", file=sys.stderr)
        return 1
    print(f"Model {manager.model_size} ready in {time.monotonic() - started:.1f}s")

    if args.file:
        mode = RecordingMode.SYSTEM_ONLY
        sources: dict[AudioSource, Source] = {
            AudioSource.SYSTEM: ArraySource.from_file(AudioSource.SYSTEM, args.file, realtime=True)
        }
    else:
        mode = RecordingMode(args.mode)
        backend = SoundDeviceBackend()
        listing = list_devices(backend, settings.system_device_hint)
        selection = DeviceSelection(
            mic=args.mic or listing.default_mic, system=args.system or listing.suggested_system
        )
        try:
            validate_selection(mode, selection)
        except CaptureError as exc:
            print(exc, file=sys.stderr)
            return 2
        sources = {
            kind: DeviceSource(backend, kind, selection.for_source(kind) or "")
            for kind in MODE_SOURCES[mode]
        }

    store = MemoryStore()
    clock_start = 0.0

    async def publish(event: TranscriptEvent) -> None:
        now = time.monotonic() - clock_start
        if isinstance(event, TranscriptInterim) and event.text:
            print(f"  … {event.speaker_label:<7} {event.text}")
        elif isinstance(event, TranscriptFinal):
            lag = now - event.end_ms / 1000
            print(
                f"  ✔ [{event.start_ms / 1000:6.1f}s] {event.speaker_label:<7} {event.text}"
                f"   (final {lag:.1f}s after speech ended)"
            )
        elif isinstance(event, TranscriptGap):
            print(f"  ✖ gap {event.start_ms / 1000:.1f}-{event.end_ms / 1000:.1f}s")
        elif isinstance(event, TranscriptionStatus):
            print(f"  status: {event.state} {event.message or ''}")

    transcriber = WhisperTranscriber(manager)
    wanted = clean_terms(str(args.terms).split(","))
    terms = transcriber.fit_terms(wanted)
    if wanted:
        print(f"Using {len(terms)} of {len(wanted)} names and terms")
    service = TranscriptionService(
        "check",
        mode,
        transcriber,
        store,
        publish,
        TranscriptionConfig(language=str(args.language), terms=tuple(terms)),
    )
    await service.start()
    engine = CaptureEngine(sources, service.submit, pipeline_config(settings))
    engine.start()
    clock_start = time.monotonic()
    print(f"Listening for {args.seconds:.0f}s ({mode.value})…")
    try:
        await asyncio.sleep(args.seconds)
    finally:
        await asyncio.to_thread(engine.stop)
        await service.drain()
    print(f"\n{len(store.rows)} final segments.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="stenivo-transcribe-check", description=__doc__)
    parser.add_argument("--prepare", action="store_true", help="download the model if needed")
    parser.add_argument("--model", help="Whisper model size (default from settings)")
    parser.add_argument("--file", type=Path, help="replay an audio file instead of devices")
    parser.add_argument(
        "--mode",
        choices=[m.value for m in RecordingMode if m is not RecordingMode.IMPORTED],
        default=RecordingMode.VIRTUAL.value,
    )
    parser.add_argument("--mic")
    parser.add_argument("--system")
    parser.add_argument("--seconds", type=float, default=30.0)
    parser.add_argument("--language", default="en")
    parser.add_argument("--terms", default="", help="names and terms to know, comma-separated")
    return asyncio.run(run(parser.parse_args(argv)))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
