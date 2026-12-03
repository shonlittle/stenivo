from __future__ import annotations

import os
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from stenivo.app import create_app
from stenivo.config import Settings

TEST_TOKEN = "test-session-token-0123456789"


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the developer's shell and .env out of tests."""
    for key in list(os.environ):
        if key.startswith("STENIVO_") or key == "ANTHROPIC_API_KEY":
            monkeypatch.delenv(key)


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
    )


@pytest.fixture
async def client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as http,
    ):
        yield http


@pytest.fixture
def auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {TEST_TOKEN}"}
