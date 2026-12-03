from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from stenivo.config import Settings
from tests.conftest import TEST_TOKEN


async def test_health_is_public(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_api_requires_token(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/info")).status_code == 401
    bad = await client.get("/api/info", headers={"Authorization": "Bearer wrong"})
    assert bad.status_code == 401


@pytest.mark.parametrize(
    "headers",
    [{"Authorization": f"Bearer {TEST_TOKEN}"}, {"X-Stenivo-Token": TEST_TOKEN}],
)
async def test_info_with_token(client: httpx.AsyncClient, headers: dict[str, str]) -> None:
    response = await client.get("/api/info", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Stenivo"
    assert body["processing"]["transcription_is_local"] is True
    assert body["processing"]["llm_provider"] == "anthropic"
    assert body["processing"]["llm_is_local"] is False


async def test_foreign_host_rejected(client: httpx.AsyncClient, auth: dict[str, str]) -> None:
    # DNS-rebinding: attacker domain resolving to 127.0.0.1
    response = await client.get("/api/info", headers={**auth, "Host": "evil.example"})
    assert response.status_code == 400


async def test_security_headers(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/health")
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    assert response.headers["X-Content-Type-Options"] == "nosniff"


async def test_no_cors(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in response.headers


async def test_index_injects_token(client: httpx.AsyncClient) -> None:
    response = await client.get("/")
    assert response.status_code == 200
    assert f'<meta name="stenivo-token" content="{TEST_TOKEN}" />' in response.text
    assert response.headers["Cache-Control"] == "no-store"


async def test_spa_fallback_and_static_files(client: httpx.AsyncClient) -> None:
    deep = await client.get("/meetings/123")
    assert "stenivo-token" in deep.text
    asset = await client.get("/assets/app.js")
    assert asset.text == "console.log('stenivo')"


async def test_unknown_api_path_is_404_not_index(
    client: httpx.AsyncClient, auth: dict[str, str]
) -> None:
    response = await client.get("/api/does-not-exist", headers=auth)
    assert response.status_code == 404
    assert "stenivo-token" not in response.text


async def test_path_traversal_blocked(client: httpx.AsyncClient) -> None:
    response = await client.get("/..%2F..%2Fpyproject.toml")
    assert "[project]" not in response.text


async def test_missing_frontend_build(settings: Settings) -> None:
    from stenivo.app import create_app

    missing = settings.model_copy(update={"frontend_dist": settings.data_dir / "nope"})
    app = create_app(missing)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as http:
        response = await http.get("/")
    assert "frontend has not been built" in response.text
    assert TEST_TOKEN not in response.text


async def test_lifespan_creates_data_dir(client: httpx.AsyncClient, settings: Settings) -> None:
    assert settings.data_dir.is_dir()
    assert settings.logs_dir.is_dir()


def test_safe_child_rejects_escape(tmp_path: Path) -> None:
    from stenivo.app import _safe_child  # pyright: ignore[reportPrivateUsage]

    root = tmp_path / "dist"
    root.mkdir()
    assert _safe_child(root.resolve(), "../secret.txt") is None
    assert _safe_child(root.resolve(), "/etc/passwd") is None
    assert _safe_child(root.resolve(), "assets/app.js") == root.resolve() / "assets/app.js"
