"""Getting attention when a meeting seems over (M17, D47)."""

from __future__ import annotations

import pytest

from stenivo.session import notify
from stenivo.session.notify import MESSAGE, MacNotifier


def test_the_notification_carries_no_meeting_content() -> None:
    assert MESSAGE == "Is your meeting over? Recording stops soon unless you keep it going."


def test_without_notifications_it_only_brings_the_window_forward(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_popen(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("no notification expected")

    monkeypatch.setattr(notify.subprocess, "Popen", no_popen)
    calls: list[str] = []
    notifier = MacNotifier(notify=False)
    notifier.meeting_may_have_ended()  # no window yet: nothing happens
    notifier.bring_forward = lambda: calls.append("front")
    notifier.meeting_may_have_ended()
    assert calls == ["front"]


def test_a_failing_window_is_not_fatal() -> None:
    def broken() -> None:
        raise RuntimeError("window closed")

    notifier = MacNotifier(notify=False)
    notifier.bring_forward = broken
    notifier.meeting_may_have_ended()


def test_the_notification_is_a_fixed_script(monkeypatch: pytest.MonkeyPatch) -> None:
    launched: list[list[str]] = []

    def fake_popen(args: list[str], **_kwargs: object) -> None:
        launched.append(args)

    monkeypatch.setattr(notify.sys, "platform", "darwin")
    monkeypatch.setattr(notify.shutil, "which", lambda _name: "/usr/bin/osascript")
    monkeypatch.setattr(notify.subprocess, "Popen", fake_popen)
    MacNotifier(notify=True).meeting_may_have_ended()
    [args] = launched
    assert args[:2] == ["/usr/bin/osascript", "-e"]
    assert MESSAGE in args[2]
    assert 'with title "Stenivo"' in args[2]
