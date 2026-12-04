"""Session REST endpoints and the live WebSocket."""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from stenivo.app import create_app
from stenivo.audio.sources import ArraySource, Source
from stenivo.config import Settings
from stenivo.domain.enums import AudioSource
from stenivo.llm.fake import DemoLLMProvider
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides
from stenivo.transcription.fake import FakeTranscriber
from tests.audio_fakes import FakeBackend, silence, standard_devices, tone
from tests.conftest import TEST_TOKEN
from tests.session_helpers import wait_until_done

AUDIO = np.concatenate([tone(1.0), silence(1.5), tone(1.0), silence(1.5)])
PROTOCOLS = ["stenivo", TEST_TOKEN]


def source(kind: AudioSource, device_name: str) -> Source:
    return ArraySource(kind, AUDIO, realtime=True, name=device_name)


@pytest.fixture
def api(settings: Settings) -> Iterator[TestClient]:
    app = create_app(
        settings,
        overrides=Overrides(
            secret_store=MemorySecretStore(),
            audio_backend=FakeBackend(devices=standard_devices(), default_index=0),
            source_factory=source,
            transcriber_factory=lambda _u: FakeTranscriber(),
            llm_factory=lambda _u: DemoLLMProvider(),
        ),
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        client.headers["Authorization"] = f"Bearer {TEST_TOKEN}"
        yield client


def new_meeting(api: TestClient, **body: Any) -> str:
    response = api.post("/api/meetings", json=body)
    assert response.status_code == 201
    return str(response.json()["id"])


def test_session_rest_flow(api: TestClient) -> None:
    meeting_id = new_meeting(api, mode="in_person")
    assert api.get("/api/session").json() == {"meeting_id": None}
    snap = api.get(f"/api/meetings/{meeting_id}/session").json()
    assert snap["status"] == "draft"
    assert snap["allowed_actions"] == ["start"]

    started = api.post(f"/api/meetings/{meeting_id}/session/start", json={})
    assert started.status_code == 200, started.text
    assert started.json()["status"] == "recording"
    assert api.get("/api/session").json() == {"meeting_id": meeting_id}

    assert api.post(f"/api/meetings/{meeting_id}/session/pause").json()["status"] == "paused"
    assert api.post(f"/api/meetings/{meeting_id}/session/pause").status_code == 409
    assert api.post(f"/api/meetings/{meeting_id}/session/resume").json()["status"] == "recording"
    stopped = api.post(f"/api/meetings/{meeting_id}/session/stop").json()
    assert stopped["status"] == "finalizing"
    assert stopped["allowed_actions"] == []
    assert api.get("/api/session").json() == {"meeting_id": None}
    done = wait_until_done(api, meeting_id)
    assert done["status"] == "completed"
    assert done["attention"] is None


def test_session_errors(api: TestClient) -> None:
    assert api.post("/api/meetings/nope/session/start").status_code == 404
    meeting_id = new_meeting(api)
    assert api.post(f"/api/meetings/{meeting_id}/session/stop").status_code == 409
    bad = api.post(f"/api/meetings/{meeting_id}/session/start", json={"echo_gate_seconds": 99})
    assert bad.status_code == 422
    assert api.post(f"/api/meetings/{meeting_id}/session/start").status_code == 200
    assert api.delete(f"/api/meetings/{meeting_id}").status_code == 409  # still recording
    api.post(f"/api/meetings/{meeting_id}/session/stop")
    no_auth = api.post(
        f"/api/meetings/{meeting_id}/session/start", headers={"Authorization": "Bearer x"}
    )
    assert no_auth.status_code == 401


def test_websocket_streams_live_events(api: TestClient) -> None:
    meeting_id = new_meeting(api)
    with api.websocket_connect(
        f"ws://127.0.0.1/api/meetings/{meeting_id}/events", subprotocols=PROTOCOLS
    ) as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        assert hello["snapshot"]["status"] == "draft"
        api.post(f"/api/meetings/{meeting_id}/session/start")
        seen: dict[str, int] = {}
        last_seq = hello["seq"]
        deadline = time.monotonic() + 8
        while seen.get("transcript.final", 0) < 1 and time.monotonic() < deadline:
            event = ws.receive_json()
            if event["type"] == "ping":
                continue
            assert event["seq"] > last_seq
            assert event["meeting_id"] == meeting_id
            last_seq = event["seq"]
            seen[event["type"]] = seen.get(event["type"], 0) + 1
        api.post(f"/api/meetings/{meeting_id}/session/stop")
    assert seen.get("transcript.final", 0) >= 1
    assert seen.get("audio.level", 0) > 5
    assert "session.state" in seen


@pytest.mark.parametrize(
    ("protocols", "headers"),
    [
        (None, {}),
        (["stenivo", "wrong-token"], {}),
        (["other", TEST_TOKEN], {}),
        (PROTOCOLS, {"origin": "https://evil.example"}),
    ],
)
def test_websocket_rejects_unauthorized(
    api: TestClient, protocols: list[str] | None, headers: dict[str, str]
) -> None:
    meeting_id = new_meeting(api)
    with (
        pytest.raises(WebSocketDisconnect) as closed,
        api.websocket_connect(
            f"ws://127.0.0.1/api/meetings/{meeting_id}/events",
            subprotocols=protocols,
            headers=headers,
        ) as ws,
    ):
        ws.receive_json()
    assert closed.value.code == 1008


def test_websocket_allows_local_origins(api: TestClient) -> None:
    meeting_id = new_meeting(api)
    for origin in ("http://127.0.0.1:5173", "http://localhost:8765"):
        with api.websocket_connect(
            f"ws://127.0.0.1/api/meetings/{meeting_id}/events",
            subprotocols=PROTOCOLS,
            headers={"origin": origin},
        ) as ws:
            assert ws.receive_json()["type"] == "hello"


def test_websocket_unknown_meeting(api: TestClient) -> None:
    with (
        pytest.raises(WebSocketDisconnect) as closed,
        api.websocket_connect(
            "ws://127.0.0.1/api/meetings/missing/events", subprotocols=PROTOCOLS
        ) as ws,
    ):
        ws.receive_json()
    assert closed.value.code == 4404
