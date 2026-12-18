from __future__ import annotations

import httpx
import pytest

from stenivo.secrets import MemorySecretStore

Auth = dict[str, str]


async def create(client: httpx.AsyncClient, auth: Auth, **body: object) -> dict[str, object]:
    response = await client.post("/api/meetings", json=body, headers=auth)
    assert response.status_code == 201, response.text
    return response.json()


async def test_meetings_require_token(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/meetings")).status_code == 401
    assert (await client.post("/api/meetings", json={})).status_code == 401


async def test_crud_round_trip(client: httpx.AsyncClient, auth: Auth) -> None:
    created = await create(
        client, auth, title="Kickoff", mode="in_person", participants=[{"display_name": "Ana"}]
    )
    meeting_id = created["id"]
    assert created["status"] == "draft"
    assert created["template_id"] == "general"

    got = (await client.get(f"/api/meetings/{meeting_id}", headers=auth)).json()
    assert got["title"] == "Kickoff"
    assert got["participants"][0]["display_name"] == "Ana"

    patched = await client.patch(
        f"/api/meetings/{meeting_id}", json={"title": "Kickoff v2"}, headers=auth
    )
    assert patched.json()["title"] == "Kickoff v2"

    notes = await client.put(
        f"/api/meetings/{meeting_id}/manual-notes", json={"body_md": "hello"}, headers=auth
    )
    assert notes.status_code == 200
    assert "updated_at" in notes.json()

    page = (await client.get("/api/meetings", params={"q": "kickoff"}, headers=auth)).json()
    assert page["total"] == 1
    assert page["items"][0]["participants"] == ["Ana"]

    transcript = await client.get(f"/api/meetings/{meeting_id}/transcript", headers=auth)
    assert transcript.json() == {"items": [], "next_after_id": None}

    assert (await client.delete(f"/api/meetings/{meeting_id}", headers=auth)).status_code == 204
    assert (await client.get(f"/api/meetings/{meeting_id}", headers=auth)).status_code == 404


async def test_list_query_parameters(client: httpx.AsyncClient, auth: Auth) -> None:
    for title in ("b", "a", "c"):
        await create(client, auth, title=title)
    response = await client.get(
        "/api/meetings", params={"sort": "title", "order": "asc", "limit": 2}, headers=auth
    )
    body = response.json()
    assert [i["title"] for i in body["items"]] == ["a", "b"]
    assert body["total"] == 3


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"title": ""}, 422),
        ({"title": "x" * 201}, 422),
        ({"mode": "telepathy"}, 422),
        ({"template_id": "missing"}, 422),
        ({"status": "completed"}, 422),  # status is not client-settable
        ({"participants": [{"display_name": ""}]}, 422),
    ],
)
async def test_create_validation(
    client: httpx.AsyncClient, auth: Auth, body: dict[str, object], status: int
) -> None:
    response = await client.post("/api/meetings", json=body, headers=auth)
    assert response.status_code == status, response.text


async def test_patch_cannot_set_status(client: httpx.AsyncClient, auth: Auth) -> None:
    meeting_id = (await create(client, auth))["id"]
    response = await client.patch(
        f"/api/meetings/{meeting_id}", json={"status": "completed"}, headers=auth
    )
    assert response.status_code == 422


async def test_unknown_meeting_is_404(client: httpx.AsyncClient, auth: Auth) -> None:
    for method, path in [
        ("GET", "/api/meetings/nope"),
        ("PATCH", "/api/meetings/nope"),
        ("DELETE", "/api/meetings/nope"),
        ("GET", "/api/meetings/nope/transcript"),
    ]:
        response = await client.request(method, path, json={}, headers=auth)
        assert response.status_code == 404, (method, path)


async def test_list_validation(client: httpx.AsyncClient, auth: Auth) -> None:
    for params in ({"limit": 0}, {"limit": 999}, {"sort": "random"}, {"offset": -1}):
        response = await client.get("/api/meetings", params=params, headers=auth)
        assert response.status_code == 422, params


async def test_templates(client: httpx.AsyncClient, auth: Auth) -> None:
    templates = (await client.get("/api/templates", headers=auth)).json()
    ids = [t["id"] for t in templates]
    assert ids[0] == "general"
    assert {"job_interview", "standup", "technical"} <= set(ids)
    assert templates[0]["definition"]["sections"][0]["kind"] == "discussion_point"
    assert (await client.get("/api/templates/missing", headers=auth)).status_code == 404


async def test_settings_api(client: httpx.AsyncClient, auth: Auth) -> None:
    view = (await client.get("/api/settings", headers=auth)).json()
    assert view["values"]["theme"] == "system"
    assert view["locked"] == ["find_topics"]  # tests lock it off (conftest)

    ok = await client.patch("/api/settings", json={"theme": "dark"}, headers=auth)
    assert ok.json()["values"]["theme"] == "dark"
    bad = await client.patch("/api/settings", json={"theme": "neon"}, headers=auth)
    assert bad.status_code == 422
    unknown = await client.patch("/api/settings", json={"nope": 1}, headers=auth)
    assert unknown.status_code == 422


async def test_credentials_are_write_only(
    client: httpx.AsyncClient, auth: Auth, secret_store: MemorySecretStore
) -> None:
    key = "sk-ant-api03-test-only-not-real"
    assert (await client.get("/api/settings/credentials", headers=auth)).json() == [
        {"provider": "anthropic", "configured": False, "source": "none"}
    ]
    put = await client.put(
        "/api/settings/credentials/anthropic", json={"api_key": key}, headers=auth
    )
    assert put.status_code == 204
    assert secret_store.get("anthropic") == key

    for path in ("/api/settings", "/api/settings/credentials", "/api/openapi.json"):
        body = (await client.get(path, headers=auth)).text
        assert key not in body, path
    status = (await client.get("/api/settings/credentials", headers=auth)).json()
    assert status == [{"provider": "anthropic", "configured": True, "source": "keychain"}]

    assert (
        await client.delete("/api/settings/credentials/anthropic", headers=auth)
    ).status_code == 204
    assert secret_store.get("anthropic") is None


async def test_credentials_validation(client: httpx.AsyncClient, auth: Auth) -> None:
    unknown = await client.put(
        "/api/settings/credentials/openai", json={"api_key": "12345678"}, headers=auth
    )
    assert unknown.status_code == 422
    short = await client.put(
        "/api/settings/credentials/anthropic", json={"api_key": "x"}, headers=auth
    )
    assert short.status_code == 422


async def test_default_template_setting_is_used(client: httpx.AsyncClient, auth: Auth) -> None:
    custom = (await client.post("/api/templates", json={"from_id": "standup"}, headers=auth)).json()
    await client.patch("/api/settings", json={"default_template_id": custom["id"]}, headers=auth)
    general = (await client.post("/api/meetings", json={}, headers=auth)).json()
    assert general["template_id"] == custom["id"]
    # A typed meeting still gets its type's built-in.
    typed = await client.post("/api/meetings", json={"meeting_type": "technical"}, headers=auth)
    assert typed.json()["template_id"] == "technical"

    # A default that no longer exists falls back to General instead of failing.
    bad = await client.patch("/api/settings", json={"default_template_id": "missing"}, headers=auth)
    assert bad.status_code == 200
    response = await client.post("/api/meetings", json={}, headers=auth)
    assert response.status_code == 201
    assert response.json()["template_id"] == "general"
