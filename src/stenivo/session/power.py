"""Sleep and wake while recording.

Two parts:

* ``KeepAwake`` asks macOS not to *idle*-sleep while a meeting records
  (``caffeinate -i``, tied to our process id so it ends with us). Closing the
  lid or choosing Sleep still sleeps the Mac; that is the user's call.
* ``SleepDetector`` notices that the Mac slept anyway. On macOS
  ``time.monotonic`` stops during sleep while the wall clock keeps going, so
  a wall-clock jump much larger than the monotonic one means sleep. The
  meeting clock is monotonic too, so the transcript timeline simply skips the
  sleep; the controller tells the user, and the audio pipelines reopen any
  device that stopped delivering after wake (their device-lost recovery).
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from typing import Protocol

logger = logging.getLogger(__name__)

SLEEP_THRESHOLD_SECONDS = 20.0


class KeepAwake(Protocol):
    def hold(self) -> None: ...
    def release(self) -> None: ...


class NoKeepAwake:
    """Tests and non-macOS systems."""

    def hold(self) -> None:
        return None

    def release(self) -> None:
        return None


class CaffeinateKeepAwake:
    """``caffeinate -i -w <pid>``: no idle sleep until released or we exit."""

    def __init__(self, executable: str = "/usr/bin/caffeinate") -> None:
        self._executable = executable
        self._process: subprocess.Popen[bytes] | None = None

    def hold(self) -> None:
        if self._process is not None and self._process.poll() is None:
            return
        try:
            self._process = subprocess.Popen(  # noqa: S603 - fixed executable and arguments
                [self._executable, "-i", "-w", str(os.getpid())],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            logger.warning("Could not prevent idle sleep while recording")
            self._process = None
            return
        logger.info("Idle sleep prevented while recording")

    def release(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
        logger.info("Idle sleep allowed again")


def default_keep_awake() -> KeepAwake:
    if sys.platform == "darwin" and shutil.which("caffeinate"):
        return CaffeinateKeepAwake(shutil.which("caffeinate") or "/usr/bin/caffeinate")
    return NoKeepAwake()


class SleepDetector:
    """Call ``check()`` regularly; it returns how long the machine slept, if it did."""

    def __init__(
        self,
        *,
        wall: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
        threshold_s: float = SLEEP_THRESHOLD_SECONDS,
    ) -> None:
        self._wall = wall
        self._monotonic = monotonic
        self._threshold = threshold_s
        self._last = (wall(), monotonic())

    def check(self) -> float | None:
        wall, mono = self._wall(), self._monotonic()
        last_wall, last_mono = self._last
        self._last = (wall, mono)
        missing = (wall - last_wall) - (mono - last_mono)
        return missing if missing >= self._threshold else None
