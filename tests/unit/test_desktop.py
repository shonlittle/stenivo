"""The desktop window's page-facing API (the window itself is smoke-tested by hand)."""

from __future__ import annotations

import plistlib

from stenivo.desktop import ICON, MAX_TITLE, WindowApi, clean_title


class FakeWindow:
    def __init__(self) -> None:
        self.on_top = False
        self.titles: list[str] = []

    def set_title(self, title: str) -> None:
        self.titles.append(title)


def test_titles_are_short_plain_text() -> None:
    assert clean_title("● REC — Stenivo") == "● REC — Stenivo"
    assert clean_title("  a\n\tb  ") == "a b"
    assert clean_title("") == "Stenivo"
    assert len(clean_title("x" * 500)) == MAX_TITLE


def test_api_sets_on_top_and_title() -> None:
    api = WindowApi()
    assert api.set_on_top(True) is True  # no window yet: harmless
    window = FakeWindow()
    api.attach(window)
    api.set_on_top(True)
    api.set_title("● REC — Stenivo")
    assert window.on_top is True
    assert window.titles == ["● REC — Stenivo"]


def test_app_icon_is_there_and_named_in_the_plist() -> None:
    assert ICON.read_bytes()[:4] == b"icns"
    plist = plistlib.loads((ICON.parent / "Info.plist").read_bytes())
    assert plist["CFBundleIconFile"] == ICON.stem
