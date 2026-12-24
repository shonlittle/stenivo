"""``uv run stenivo-audio-check``: try audio capture without the app.

Lists devices, then records for a few seconds in the chosen mode and prints
levels, warnings and detected utterances (timestamps only — no text, nothing
sent anywhere). With ``--save DIR`` the raw audio is written as FLAC.
"""

from __future__ import annotations

import argparse
import sys
import threading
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
from stenivo.audio.recorder import FlacRecorder
from stenivo.audio.sources import DeviceSource, Source
from stenivo.audio.types import (
    AudioEvent,
    LevelEvent,
    StatusEvent,
    UtteranceEvent,
    WarningEvent,
)
from stenivo.config import Settings
from stenivo.domain.enums import AudioSource, RecordingMode


def _bar(level: float, width: int = 20) -> str:
    filled = round(level * width)
    return "█" * filled + "·" * (width - filled)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="stenivo-audio-check", description=__doc__)
    parser.add_argument("--list", action="store_true", help="list input devices and exit")
    parser.add_argument(
        "--mode",
        choices=[m.value for m in RecordingMode if m is not RecordingMode.IMPORTED],
        default=RecordingMode.VIRTUAL.value,
    )
    parser.add_argument("--seconds", type=float, default=10.0)
    parser.add_argument("--mic", help="microphone device name (default: system default)")
    parser.add_argument("--system", help="system-audio device name (default: BlackHole)")
    parser.add_argument("--save", type=Path, help="also write FLAC files to this directory")
    args = parser.parse_args(argv)

    settings = Settings()
    backend = SoundDeviceBackend()
    listing = list_devices(backend, settings.system_device_hint)
    print("Input devices:")
    for d in listing.devices:
        tags = [
            tag for tag, on in (("default", d.is_default), ("system", d.suggested_for_system)) if on
        ]
        suffix = f"  {', '.join(tags)}" if tags else ""
        print(f"  [{d.index:>2}] {d.name}  ({d.input_channels} ch){suffix}")
    if args.list:
        return 0

    mode = RecordingMode(args.mode)
    selection = DeviceSelection(
        mic=args.mic or listing.default_mic, system=args.system or listing.suggested_system
    )
    try:
        validate_selection(mode, selection)
    except CaptureError as exc:
        print(f"\n{exc}", file=sys.stderr)
        return 2

    sources: dict[AudioSource, Source] = {}
    for kind in MODE_SOURCES[mode]:
        name = selection.for_source(kind) or ""  # validated above
        sources[kind] = DeviceSource(backend, kind, name)
        print(f"{kind.value:>6}: {name}")

    levels: dict[AudioSource, float] = {}
    lock = threading.Lock()

    def emit(event: AudioEvent) -> None:
        with lock:
            if isinstance(event, LevelEvent):
                levels[event.source] = event.level
            elif isinstance(event, UtteranceEvent):
                u = event.utterance
                print(
                    f"\n  utterance  {u.source.value:<6} {u.start_ms / 1000:6.2f}s → "
                    f"{u.end_ms / 1000:6.2f}s  ({u.duration_ms / 1000:.1f}s)"
                )
            elif isinstance(event, WarningEvent):
                state = "WARNING" if event.active else "cleared"
                print(f"\n  {state} [{event.source.value}] {event.code}: {event.message}")
            elif isinstance(event, StatusEvent) and event.message:
                print(f"\n  {event.source.value}: {event.state.value} — {event.message}")

    save_dir: Path | None = args.save
    recorder = None
    if save_dir is not None:
        save_dir.mkdir(parents=True, exist_ok=True)
        recorder = FlacRecorder(save_dir, "audio-check")
    engine = CaptureEngine(
        sources,
        emit,
        pipeline_config(settings),
        on_audio=recorder.write if recorder else None,
    )
    print(f"\nRecording {args.seconds:.0f}s in {mode.value} mode (Ctrl-C to stop)…")
    try:
        engine.start()
    except CaptureError as exc:
        print(f"Could not start: {exc}", file=sys.stderr)
        return 1
    peaks: dict[AudioSource, float] = dict.fromkeys(sources, 0.0)
    try:
        end = time.monotonic() + args.seconds
        while time.monotonic() < end:
            time.sleep(0.25)
            with lock:
                line = "  ".join(f"{k.value:>6} {_bar(levels.get(k, 0.0))}" for k in sources)
                for k in sources:
                    peaks[k] = max(peaks[k], levels.get(k, 0.0))
            print(f"\r{line}", end="", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        engine.stop()
    print("\n\nPeak level per source: " + ", ".join(f"{k.value} {v:.2f}" for k, v in peaks.items()))
    if recorder is not None and save_dir is not None:
        for f in recorder.close():
            print(f"Saved {save_dir / f.relative_path}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
