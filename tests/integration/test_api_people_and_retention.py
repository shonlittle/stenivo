"""M7 APIs: participant edits, speaker matching, retention, provider info."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from stenivo.domain.meeting import MeetingCreate, ParticipantIn
from stenivo.services import Services
from stenivo.storage.transcripts import GAP_PROVIDER
from stenivo.transcription.whisper import WhisperModelManager
from tests.integration.test_api_export import services_of

Auth = dict[str, str]


async def meeting_with_speech(client: httpx.AsyncClient) -> str:
    svc = services_of(client)
    detail = await svc.meetings.create(
        MeetingCreate(
            title="1:1",
            participants=[ParticipantIn(display_name="Ana"), ParticipantIn(display_name="Bo")],
        ),
        default_template_id="general",
    )
    for source, label, text in [
        ("mic", "Me", "Hello."),
        ("system", "Others", "Hi there."),
        ("system", "Others", "Shall we start?"),
    ]:
        await svc.transcripts.add_segment(
            detail.id,
            source=source,
            speaker_label=label,
            start_ms=0,
            end_ms=900,
            text=text,
            provider="fake",
        )
    await svc.transcripts.add_segment(
        detail.id,
        source="mic",
        speaker_label="—",
        start_ms=1000,
        end_ms=2000,
        text="[gap]",
        provider=GAP_PROVIDER,
    )
    return detail.id


async def test_match_speakers_to_participants(client: httpx.AsyncClient, auth: Auth) -> None:
    meeting_id = await meeting_with_speech(client)
    base = f"/api/meetings/{meeting_id}"
    speakers = (await client.get(f"{base}/speakers", headers=auth)).json()
    assert [(s["source"], s["speaker_label"], s["segments"]) for s in speakers] == [
        ("mic", "Me", 1),
        ("system", "Others", 2),
    ]  # gap markers are not speakers
    ana, bo = (await client.get(base, headers=auth)).json()["participants"]

    saved = await client.put(
        f"{base}/speakers",
        json={
            "assignments": [
                {"source": "mic", "speaker_label": "Me", "participant_id": ana["id"]},
                {"source": "system", "speaker_label": "Others", "participant_id": bo["id"]},
            ]
        },
        headers=auth,
    )
    assert saved.status_code == 200, saved.text
    assert [s["participant_id"] for s in saved.json()] == [ana["id"], bo["id"]]

    transcript = (await client.get(f"{base}/transcript", headers=auth)).json()["items"]
    assert [s["speaker_name"] for s in transcript] == ["Ana", "Bo", "Bo", None]
    assert transcript[0]["speaker_label"] == "Me"  # the original label is kept

    export = (await client.get(f"{base}/export?format=json", headers=auth)).json()
    assert [s["speaker"] for s in export["transcript"]][:2] == ["Ana", "Bo"]

    # Renaming keeps the match; removing the participant clears it.
    patched = await client.patch(
        base,
        json={"participants": [{"id": ana["id"], "display_name": "Ana Lima"}]},
        headers=auth,
    )
    assert patched.status_code == 200, patched.text
    assert [p["id"] for p in patched.json()["participants"]] == [ana["id"]]
    transcript = (await client.get(f"{base}/transcript", headers=auth)).json()["items"]
    assert [s["speaker_name"] for s in transcript][:2] == ["Ana Lima", None]

    cleared = await client.put(
        f"{base}/speakers",
        json={"assignments": [{"source": "mic", "speaker_label": "Me", "participant_id": None}]},
        headers=auth,
    )
    assert [s["participant_id"] for s in cleared.json()] == [None, None]


async def test_speaker_validation(client: httpx.AsyncClient, auth: Auth) -> None:
    meeting_id = await meeting_with_speech(client)
    other = await meeting_with_speech(client)
    stranger = (await client.get(f"/api/meetings/{other}", headers=auth)).json()["participants"][0]
    url = f"/api/meetings/{meeting_id}/speakers"

    def body(**a: object) -> dict[str, object]:
        return {"assignments": [{"source": "mic", "speaker_label": "Me", **a}]}

    foreign = await client.put(url, json=body(participant_id=stranger["id"]), headers=auth)
    assert foreign.status_code == 422
    bad_source = await client.put(
        url,
        json={"assignments": [{"source": "x", "speaker_label": "Me", "participant_id": None}]},
        headers=auth,
    )
    assert bad_source.status_code == 422
    unknown = await client.get("/api/meetings/nope/speakers", headers=auth)
    assert unknown.status_code == 404


async def test_participant_edit_rejects_foreign_ids(client: httpx.AsyncClient, auth: Auth) -> None:
    meeting_id = await meeting_with_speech(client)
    response = await client.patch(
        f"/api/meetings/{meeting_id}",
        json={"participants": [{"id": 999_999, "display_name": "X"}]},
        headers=auth,
    )
    assert response.status_code == 422


async def test_participants_reorder_and_add(client: httpx.AsyncClient, auth: Auth) -> None:
    meeting_id = await meeting_with_speech(client)
    url = f"/api/meetings/{meeting_id}"
    ana, bo = (await client.get(url, headers=auth)).json()["participants"]
    patched = await client.patch(
        url,
        json={
            "participants": [
                {"id": bo["id"], "display_name": "Bo", "role": "PM"},
                {"display_name": "Cy", "email": "cy@example.com"},
                {"id": ana["id"], "display_name": "Ana"},
            ]
        },
        headers=auth,
    )
    people = patched.json()["participants"]
    assert [p["display_name"] for p in people] == ["Bo", "Cy", "Ana"]
    assert people[0]["id"] == bo["id"]
    assert people[0]["role"] == "PM"
    assert people[2]["id"] == ana["id"]


async def test_retention_api(client: httpx.AsyncClient, auth: Auth) -> None:
    status = (await client.get("/api/retention", headers=auth)).json()
    assert set(status) == {"last_run_at", "audio_files_deleted", "meetings_deleted", "next_run_at"}

    preview = await client.get(
        "/api/retention/preview", params={"meeting_retention_days": 30}, headers=auth
    )
    assert preview.json() == {"audio_files": 0, "meetings": 0}
    bad = await client.get(
        "/api/retention/preview", params={"audio_retention_days": 0}, headers=auth
    )
    assert bad.status_code == 422

    ran = (await client.post("/api/retention/run", headers=auth)).json()
    assert ran["last_run_at"] is not None


async def test_retention_settings_wake_the_job(
    client: httpx.AsyncClient, auth: Auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc: Services = services_of(client)
    kicked: list[bool] = []
    monkeypatch.setattr(svc.retention, "kick", lambda: kicked.append(True))
    await client.patch("/api/settings", json={"theme": "dark"}, headers=auth)
    assert kicked == []
    await client.patch("/api/settings", json={"meeting_retention_days": 90}, headers=auth)
    assert kicked == [True]


async def test_info_follows_user_settings(client: httpx.AsyncClient, auth: Auth) -> None:
    await client.patch("/api/settings", json={"llm_provider": "fake"}, headers=auth)
    processing = (await client.get("/api/info", headers=auth)).json()["processing"]
    assert processing["llm_provider"] == "fake"
    assert processing["llm_is_local"] is True


async def test_transcription_status_follows_model_setting(
    client: httpx.AsyncClient, auth: Auth
) -> None:
    await client.patch("/api/settings", json={"whisper_model": "small"}, headers=auth)
    status = (await client.get("/api/transcription", headers=auth)).json()
    assert status["model"] == "small"


def test_switching_model_size_resets_state(tmp_path: Path) -> None:
    manager = WhisperModelManager(tmp_path / "models", "base")
    manager._model = object()  # pyright: ignore[reportPrivateUsage]
    manager._state = "ready"  # pyright: ignore[reportPrivateUsage]
    manager.use("base")
    assert manager.status().state == "ready"
    manager.use("tiny")
    status = manager.status()
    assert (status.model, status.state) == ("tiny", "missing")
