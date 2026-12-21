"""Getting the user's attention: a meeting seems over (M17, D47) or a calendar
meeting is starting (M20, D55).

The question itself lives in the app (a banner); this only makes sure it is
seen: a macOS notification, and in the desktop app the window brought to the
front. Notifications never carry meeting content (no title, no names, no
transcript): they can show on a locked screen and are kept in Notification
Center.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys
from collections.abc import Callable
from typing import Protocol

logger = logging.getLogger(__name__)

TITLE = "Stenivo"
MESSAGE = "Is your meeting over? Recording stops soon unless you keep it going."
STARTING = "A meeting on your calendar is starting. Open Stenivo to record it."


class Notifier(Protocol):
    """Each call is once per question, on the event loop, and must not block."""

    def meeting_may_have_ended(self) -> None: ...

    def meeting_starting(self) -> None: ...


class NoNotifier:
    def meeting_may_have_ended(self) -> None:
        pass

    def meeting_starting(self) -> None:
        pass


class MacNotifier:
    """``osascript`` notification; ``bring_forward`` is set by the desktop window."""

    def __init__(self, *, notify: bool = True) -> None:
        self._notify = notify and sys.platform == "darwin"
        self.bring_forward: Callable[[], None] | None = None

    def meeting_may_have_ended(self) -> None:
        self._attention(MESSAGE)

    def meeting_starting(self) -> None:
        self._attention(STARTING)

    def _attention(self, message: str) -> None:
        if self._notify:
            self._post(message)
        if self.bring_forward is not None:
            try:
                self.bring_forward()
            except Exception as exc:  # the window may be closing
                logger.warning("Could not bring the window forward: %s", type(exc).__name__)

    def _post(self, message: str) -> None:
        osascript = shutil.which("osascript")
        if osascript is None:
            return
        script = f'display notification "{message}" with title "{TITLE}" sound name "Glass"'
        try:
            subprocess.Popen(  # noqa: S603 - fixed messages, no user content
                [osascript, "-e", script],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            logger.warning("Could not post the notification: %s", type(exc).__name__)
