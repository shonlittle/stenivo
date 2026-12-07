"""Sleep detection and the keep-awake assertion."""

from __future__ import annotations

import os
import stat
import time
from pathlib import Path

from stenivo.session.power import CaffeinateKeepAwake, SleepDetector


class Clocks:
    def __init__(self) -> None:
        self.wall = 1_000.0
        self.mono = 50.0

    def tick(self, seconds: float, *, asleep: float = 0.0) -> None:
        self.mono += seconds
        self.wall += seconds + asleep


def test_detects_sleep_from_the_wall_clock_jump() -> None:
    clocks = Clocks()
    detector = SleepDetector(wall=lambda: clocks.wall, monotonic=lambda: clocks.mono)
    clocks.tick(5)
    assert detector.check() is None
    clocks.tick(5, asleep=600)
    assert detector.check() == 600
    clocks.tick(5, asleep=3)  # clock drift / slow loop: not sleep
    assert detector.check() is None


def test_caffeinate_is_held_and_released(tmp_path: Path) -> None:
    record = tmp_path / "args"
    fake = tmp_path / "caffeinate"
    fake.write_text(f'#!/bin/sh\necho "$@" > {record}\nexec sleep 30\n')
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)

    awake = CaffeinateKeepAwake(str(fake))
    awake.hold()
    awake.hold()  # idempotent: one process
    process = awake._process  # pyright: ignore[reportPrivateUsage]
    assert process is not None
    for _ in range(100):
        if record.exists():
            break
        time.sleep(0.02)
    assert record.read_text().split() == ["-i", "-w", str(os.getpid())]
    awake.release()
    assert process.poll() is not None
    awake.release()  # safe twice


def test_missing_caffeinate_is_not_fatal(tmp_path: Path) -> None:
    awake = CaffeinateKeepAwake(str(tmp_path / "nope"))
    awake.hold()
    awake.release()
