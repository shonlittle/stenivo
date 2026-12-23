"""Stands in for ``native/stenivo-tap`` in tests: same stdout/stderr protocol.

Modes (``STENIVO_FAKE_TAP_MODE``):
  talk    3 s of a tone, 1.5 s of silence, repeated (default)
  silent  exact zeros, after reporting ``silent_while_playing``
  error   reports an error and exits
  hang    never reports ready
  app_silent, app_gone
          zeros and that status line, until told to record everything
``STENIVO_FAKE_TAP_SPEED`` plays faster than real time; ``STENIVO_FAKE_TAP_ARGS``
names a file that receives the command-line arguments as JSON.
``--list-apps`` prints ``STENIVO_FAKE_TAP_APPS`` (JSON) or two demo apps.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time

import numpy as np

RATE = 16_000
BLOCK = 1024


APPS = [
    {"bundle_id": "us.zoom.xos", "name": "Zoom", "uses_microphone": True, "playing": True},
    {"bundle_id": "com.apple.Music", "name": "Music", "uses_microphone": False, "playing": True},
]


def status(**fields: object) -> None:
    sys.stderr.write(json.dumps(fields) + "\n")
    sys.stderr.flush()


def main() -> None:
    if "--list-apps" in sys.argv:
        apps = json.loads(os.environ.get("STENIVO_FAKE_TAP_APPS", json.dumps(APPS)))
        print(json.dumps({"apps": apps}))
        return
    mode = os.environ.get("STENIVO_FAKE_TAP_MODE", "talk")
    speed = float(os.environ.get("STENIVO_FAKE_TAP_SPEED", "1"))
    if args_file := os.environ.get("STENIVO_FAKE_TAP_ARGS"):
        with open(args_file, "w") as f:
            json.dump(sys.argv[1:], f)
    if mode == "error":
        status(event="error", code="tap_failed", message="Creating the tap failed (OSStatus 1)")
        sys.exit(1)
    if mode == "hang":
        time.sleep(30)
        return

    stop = threading.Event()
    everything = threading.Event()

    def watch_stdin() -> None:
        for line in sys.stdin:  # ends at EOF: Stenivo closed our stdin
            if line.strip() == "record_everything":
                everything.set()
                status(event="recording_everything")
        stop.set()

    threading.Thread(target=watch_stdin, daemon=True).start()
    status(event="ready", device="Fake Speakers", rate=48000, channels=2)
    if mode == "silent":
        status(event="silent_while_playing")
    if mode == "app_silent":
        status(event="app_silent_while_playing")
    if mode == "app_gone":
        status(event="app_gone")

    position = 0
    cycle = int(4.5 * RATE)
    while not stop.is_set():
        index = np.arange(position, position + BLOCK)
        if mode == "silent" or (mode.startswith("app_") and not everything.is_set()):
            samples = np.zeros(BLOCK, dtype=np.float32)
        else:
            tone = 0.2 * np.sin(2 * np.pi * 440 * index / RATE)
            samples = np.where(index % cycle < 3 * RATE, tone, 0.0).astype(np.float32)
        position += BLOCK
        try:
            sys.stdout.buffer.write(samples.tobytes())
            sys.stdout.buffer.flush()
        except BrokenPipeError:
            return
        time.sleep(BLOCK / RATE / speed)


if __name__ == "__main__":
    main()
