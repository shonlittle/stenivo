"""Desktop window: ``uv run stenivo-app`` (or the Stenivo.app bundle).

Runs the same loopback server as ``stenivo`` on a background thread and shows
the UI in a native window (pywebview, WebKit) instead of a browser tab. The
page can call two things on the window, nothing else: keep it on top of other
windows (beside a video call) and mirror its title, so the recording
indicator (``● REC``) shows in the title bar and Mission Control. The backend
brings the window to the front when it asks whether a meeting has ended (M17).
"""

from __future__ import annotations

import argparse
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

import uvicorn

from stenivo.app import create_app
from stenivo.main import bootstrap
from stenivo.session.notify import MacNotifier

logger = logging.getLogger(__name__)

TITLE = "Stenivo"
MAX_TITLE = 80
# The window belongs to a Python process, so the Dock would show Python's icon.
ICON = Path(__file__).resolve().parents[2] / "packaging" / "macos" / "Stenivo.icns"


class WindowApi:
    """Exposed to the page as ``window.pywebview.api``."""

    def __init__(self) -> None:
        self._window: Any = None

    def attach(self, window: Any) -> None:
        self._window = window

    def set_on_top(self, on_top: bool) -> bool:
        if self._window is not None:
            self._window.on_top = bool(on_top)
        return bool(on_top)

    def set_title(self, title: str) -> None:
        if self._window is not None:
            self._window.set_title(clean_title(title))


def clean_title(title: object) -> str:
    """Only short plain text reaches the title bar."""
    text = " ".join(str(title).split())[:MAX_TITLE]
    return text or TITLE


def bring_forward(window: Any) -> None:
    """Show the window in front of other apps (not pinned on top)."""
    window.restore()  # pywebview hands these to the main thread itself
    window.show()
    try:  # AppKit only on the main thread
        from AppKit import NSApplication  # pyright: ignore  # PyObjC, with pywebview
        from PyObjCTools import AppHelper  # pyright: ignore

        app: Any = NSApplication.sharedApplication()  # pyright: ignore
        AppHelper.callAfter(app.activateIgnoringOtherApps_, True)  # pyright: ignore
    except Exception as exc:  # not fatal: the notification still shows
        logger.info("Could not activate the app: %s", type(exc).__name__)


def _serve(server: uvicorn.Server) -> None:
    server.run()


def _smoke_test(window: Any, results: dict[str, object]) -> None:
    """``--smoke-test``: check the page and the bridge loaded, then close."""
    try:
        for _ in range(100):
            if window.evaluate_js("document.readyState === 'complete' && !!window.pywebview"):
                break
            time.sleep(0.2)
        results["title"] = window.evaluate_js("document.title")
        results["nav"] = window.evaluate_js(
            "document.querySelector('nav[aria-label=\"Main\"]') !== null"
        )
        results["bridge"] = window.evaluate_js("typeof window.pywebview.api.set_on_top")
    except Exception as exc:
        results["error"] = repr(exc)
    finally:
        window.destroy()


def run(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="stenivo-app", description="Stenivo desktop window")
    parser.add_argument("--smoke-test", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    import webview  # heavy (PyObjC); only the desktop entry point needs it

    settings = bootstrap()
    app = create_app(settings)
    config = uvicorn.Config(app, host=settings.host, port=settings.port, log_config=None)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=_serve, args=(server,), name="stenivo-server", daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise SystemExit(
                f"Stenivo could not start on port {settings.port}. Is it already running?"
            )
        time.sleep(0.05)

    storage = Path(settings.data_dir) / "webview"
    storage.mkdir(exist_ok=True)
    os.chmod(storage, 0o700)
    webview.settings["ALLOW_DOWNLOADS"] = True  # Export
    webview.settings["ALLOW_FILE_URLS"] = False
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True

    api = WindowApi()
    window = webview.create_window(  # pyright: ignore[reportUnknownMemberType]
        TITLE,
        f"http://{settings.host}:{settings.port}/",
        js_api=api,
        width=1200,
        height=820,
        min_size=(420, 480),
        text_select=True,
    )
    api.attach(window)
    services = getattr(app.state, "services", None)
    if services is not None and isinstance(services.notifier, MacNotifier) and window is not None:
        services.notifier.bring_forward = lambda: bring_forward(window)

    def closing() -> bool:
        """Closing the window quits Stenivo: ask first if a meeting is recording."""
        services = getattr(app.state, "services", None)
        if services is None or services.sessions.active_meeting_id is None:
            return True
        return bool(
            window.create_confirmation_dialog(  # pyright: ignore[reportOptionalMemberAccess]
                "Quit while recording?",
                "The meeting stops being recorded. What was captured is kept and you can "
                "resume or finish it next time.",
            )
        )

    if window is not None:
        window.events.closing += closing
    logger.info("Desktop window opened")
    results: dict[str, object] = {}
    try:
        # Not private: keeps the theme and panel sizes between launches.
        webview.start(
            _smoke_test if args.smoke_test else None,
            (window, results) if args.smoke_test else None,
            private_mode=False,
            storage_path=str(storage),
            icon=str(ICON) if ICON.is_file() else None,
        )
    finally:
        server.should_exit = True
        thread.join(timeout=30)
        logger.info("Desktop window closed")
    if args.smoke_test:
        print(results)
        ok = results.get("nav") is True and results.get("bridge") == "function"
        raise SystemExit(0 if ok else 1)


if __name__ == "__main__":  # pragma: no cover
    run()
