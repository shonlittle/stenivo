from __future__ import annotations

import os
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from stenivo.app import create_app
from stenivo.config import Settings
from stenivo.secrets import MemorySecretStore
from stenivo.services import Services

TEST_TOKEN = "test-session-token-0123456789"


@pytest.fixture(autouse=True)
def _isolated_env(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the developer's shell and .env out of tests (live tests keep the API key)."""
    live = request.node.get_closest_marker("live") is not None
    for key in list(os.environ):
        if key.startswith("STENIVO_") or (key == "ANTHROPIC_API_KEY" and not live):
            monkeypatch.delenv(key)


@pytest.fixture(autouse=True)
def _no_real_llm(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Outside ``-m live`` no test may reach the Anthropic API, whatever the shell has."""
    if request.node.get_closest_marker("live") is not None:
        return
    import anthropic

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Tests must use a fake LLM provider (or the live marker)")

    monkeypatch.setattr(anthropic, "AsyncAnthropic", refuse)


@pytest.fixture(autouse=True)
def _no_real_ollama(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Outside ``-m live`` no test may reach a real Ollama: tests pass a mock transport."""
    if request.node.get_closest_marker("live") is not None:
        return
    from stenivo.llm import ollama_provider

    original = ollama_provider.OllamaProvider._client  # pyright: ignore[reportPrivateUsage]

    def guarded(self: ollama_provider.OllamaProvider, timeout: float) -> object:
        if self._transport is None:  # pyright: ignore[reportPrivateUsage]
            raise AssertionError("Tests must give OllamaProvider a mock transport")
        return original(self, timeout)

    monkeypatch.setattr(ollama_provider.OllamaProvider, "_client", guarded)


@pytest.fixture
def frontend_dist(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(
        "<!doctype html><html><head><title>Stenivo</title></head><body></body></html>"
    )
    (dist / "assets" / "app.js").write_text("console.log('stenivo')")
    return dist


@pytest.fixture
def settings(tmp_path: Path, frontend_dist: Path) -> Settings:
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        data_dir=tmp_path / "data",
        frontend_dist=frontend_dist,
        session_token=TEST_TOKEN,  # pyright: ignore[reportArgumentType]
        secret_store="memory",
        prevent_sleep=False,  # don't change the developer's power settings
        notify_meeting_end=False,  # no macOS notifications from tests
        find_topics=False,  # scripted LLM tests don't expect the topics call (M18 tests opt in)
        tap_helper=tmp_path / "no-tap-helper",  # tests never record this Mac's audio
        calendar="off",  # tests never read this Mac's calendar (M19 tests use a fake)
    )


@pytest.fixture
def secret_store() -> MemorySecretStore:
    return MemorySecretStore()


@pytest.fixture
async def services(settings: Settings, secret_store: MemorySecretStore) -> AsyncIterator[Services]:
    started = await Services.start(settings, secret_store)
    yield started
    await started.stop()


@pytest.fixture
async def client(
    settings: Settings, secret_store: MemorySecretStore
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings, secret_store=secret_store)
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as http,
    ):
        yield http


@pytest.fixture
def auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {TEST_TOKEN}"}


@pytest.fixture
def fake_tap_helper(tmp_path: Path) -> Path:
    """An executable that speaks the stenivo-tap protocol (tests/fake_tap_helper.py)."""
    script = Path(__file__).parent / "fake_tap_helper.py"
    helper = tmp_path / "stenivo-tap"
    helper.write_text(
        f"#!{sys.executable}\nimport runpy\nrunpy.run_path({str(script)!r}, run_name='__main__')\n"
    )
    helper.chmod(0o755)
    return helper
