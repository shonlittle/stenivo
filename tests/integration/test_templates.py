"""Meeting templates end to end: type → template, snapshot, custom CRUD (M13)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx
import pytest

from stenivo.config import Settings
from stenivo.domain.enums import MeetingStatus, MeetingType, NoteKind
from stenivo.domain.meeting import MeetingCreate, MeetingUpdate
from stenivo.domain.template import (
    BUILTIN_TEMPLATES,
    Template,
    TemplateDefinition,
    TemplateDuplicate,
    TemplatePatch,
    TemplateSection,
)
from stenivo.llm.fake import ScriptedLLMProvider
from stenivo.notes.schemas import FinalNotes, NewItem, NotesDelta
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides, Services
from stenivo.storage.errors import ConflictError

Auth = dict[str, str]


@pytest.fixture
def llm() -> ScriptedLLMProvider:
    return ScriptedLLMProvider()


@pytest.fixture
async def svc(settings: Settings, llm: ScriptedLLMProvider) -> AsyncIterator[Services]:
    services = await Services.start(
        settings, MemorySecretStore(), overrides=Overrides(llm_factory=lambda _u: llm)
    )
    yield services
    await services.stop()


async def new_meeting(svc: Services, meeting_type: MeetingType = MeetingType.GENERAL) -> str:
    detail = await svc.meetings.create(
        MeetingCreate(meeting_type=meeting_type), default_template_id="general"
    )
    return detail.id


async def start(svc: Services, meeting_id: str) -> None:
    """What the session controller persists when recording starts."""
    await svc.session_store.transition(meeting_id, "start")
    await svc.session_store.mark_started(meeting_id, datetime.now(UTC))


async def add_lines(svc: Services, meeting_id: str, n: int = 6) -> list[int]:
    return [
        await svc.transcripts.add_segment(
            meeting_id,
            source="system",
            speaker_label="Others",
            start_ms=i * 5000,
            end_ms=i * 5000 + 4000,
            text=f"Line {i} about the plan and Dana will send it",
            provider="fake",
        )
        for i in range(n)
    ]


def every_kind(ids: list[int]) -> list[NewItem]:
    return [
        NewItem(kind=kind, text=f"A {kind.value} item", evidence=[ids[i]])
        for i, kind in enumerate(NoteKind)
    ]


# ------------------------------------------------------------ type → template


async def test_the_meeting_type_picks_its_template(svc: Services) -> None:
    interview = await svc.meetings.get(await new_meeting(svc, MeetingType.JOB_INTERVIEW))
    assert interview.template_id == "job_interview"
    assert interview.template_name == "Job interview"
    assert not interview.template_locked
    custom_type = await svc.meetings.get(await new_meeting(svc, MeetingType.CUSTOM))
    assert custom_type.template_id == "general"

    # Changing the type before recording brings the new type's template...
    changed = await svc.meetings.update(
        interview.id, MeetingUpdate(meeting_type=MeetingType.STANDUP)
    )
    assert changed.template_id == "standup"
    # ...an explicit template wins over the type...
    chosen = await svc.meetings.update(
        interview.id,
        MeetingUpdate(meeting_type=MeetingType.TECHNICAL, template_id="brainstorming"),
    )
    assert (chosen.meeting_type, chosen.template_id) == (MeetingType.TECHNICAL, "brainstorming")
    # ...and editing other fields leaves the chosen template alone.
    renamed = await svc.meetings.update(interview.id, MeetingUpdate(title="Renamed"))
    assert renamed.template_id == "brainstorming"


async def test_the_template_is_frozen_once_recording_starts(svc: Services) -> None:
    mid = await new_meeting(svc, MeetingType.STANDUP)
    await start(svc, mid)
    detail = await svc.meetings.get(mid)
    assert detail.template_locked
    assert detail.template_name == "Stand-up"

    with pytest.raises(ConflictError):
        await svc.meetings.update(mid, MeetingUpdate(template_id="general"))
    # The type can still be corrected, but the notes keep their template.
    retyped = await svc.meetings.update(mid, MeetingUpdate(meeting_type=MeetingType.TECHNICAL))
    assert retyped.template_id == "standup"
    assert (await svc.templates.for_meeting(mid)).id == "standup"


async def test_a_failed_start_keeps_the_template_editable(svc: Services) -> None:
    mid = await new_meeting(svc)
    await start(svc, mid)
    await svc.session_store.revert_start(mid, previous=MeetingStatus.DRAFT)
    detail = await svc.meetings.update(mid, MeetingUpdate(template_id="standup"))
    assert detail.template_id == "standup"
    assert not detail.template_locked


# ------------------------------------------------------------------ snapshot


async def test_notes_and_summary_use_the_snapshot_not_later_edits(
    svc: Services, llm: ScriptedLLMProvider
) -> None:
    custom = await svc.templates.duplicate(TemplateDuplicate(from_id="standup", name="Team sync"))
    renamed = custom.definition.model_copy(
        update={
            "sections": [
                s.model_copy(update={"title": "Progress"})
                if s.kind is NoteKind.DISCUSSION_POINT
                else s
                for s in custom.definition.sections
            ]
        }
    )
    custom = await svc.templates.update(custom.id, TemplatePatch(definition=renamed))
    meeting = await svc.meetings.create(
        MeetingCreate(template_id=custom.id), default_template_id="general"
    )
    mid = meeting.id
    await start(svc, mid)
    ids = await add_lines(svc, mid)

    # Edit the template after the meeting started: the meeting must not notice.
    edited = custom.definition.model_copy(
        update={
            "summary_guidance": "Write a poem.",
            "sections": [TemplateSection(kind=NoteKind.DECISION, title="Changed")],
        }
    )
    await svc.templates.update(custom.id, TemplatePatch(name="Edited", definition=edited))

    llm.push(NotesDelta(rolling_summary="Sync.", add=every_kind(ids)))
    await svc.notes.run_pass(mid)
    system = llm.requests[-1].system
    assert "discussion_point: Progress." in system
    assert "Changed" not in system
    assert "poem" not in system
    kinds = {i.kind for i in await svc.notes_repo.items(mid)}
    assert kinds == STANDUP_KINDS  # decision / open question aren't stand-up sections

    llm.push(
        FinalNotes(
            executive_summary="Done.",
            add=[NewItem(kind=NoteKind.DECISION, text="Not a stand-up kind", evidence=[ids[0]])],
        )
    )
    await svc.finalizer.run(mid)
    assert "discussion_point: Progress." in llm.requests[-1].system
    assert {i.kind for i in await svc.notes_repo.items(mid)} == STANDUP_KINDS

    detail = await svc.meetings.get(mid)
    assert detail.template_name == "Team sync"
    assert (await svc.templates.for_meeting(mid)).name == "Team sync"

    # Deleting the template doesn't change the meeting either.
    await svc.templates.delete(custom.id)
    assert (await svc.templates.for_meeting(mid)).name == "Team sync"


STANDUP_KINDS = {
    NoteKind.DISCUSSION_POINT,
    NoteKind.RISK,
    NoteKind.ACTION_ITEM,
    NoteKind.FOLLOW_UP,
}


@pytest.mark.parametrize("template", BUILTIN_TEMPLATES, ids=lambda t: t.id)
async def test_each_builtin_shapes_the_notes(
    svc: Services, llm: ScriptedLLMProvider, template: Template
) -> None:
    """Golden check per built-in: its headings reach the prompt and only its kinds survive."""
    meeting = await svc.meetings.create(
        MeetingCreate(template_id=template.id), default_template_id="general"
    )
    ids = await add_lines(svc, meeting.id)
    llm.push(NotesDelta(rolling_summary="Summary.", add=every_kind(ids)))
    await svc.notes.run_pass(meeting.id)

    system = llm.requests[-1].system
    for section in template.definition.sections:
        assert f"- {section.kind.value}: {section.title}." in system
    assert template.definition.summary_guidance in system
    view = await svc.notes.view(meeting.id)
    assert {i.kind for i in view.items} == template.definition.kinds


# ---------------------------------------------------------- custom templates


async def test_custom_template_crud_over_the_api(client: httpx.AsyncClient, auth: Auth) -> None:
    made = await client.post("/api/templates", json={"from_id": "standup"}, headers=auth)
    assert made.status_code == 201
    custom = made.json()
    assert (custom["id"], custom["name"], custom["is_builtin"]) == (
        "stand-up-copy",
        "Stand-up (copy)",
        False,
    )
    again = await client.post("/api/templates", json={"from_id": "standup"}, headers=auth)
    assert again.json()["id"] == "stand-up-copy-2"

    definition = {
        "summary_guidance": "Short.",
        "sections": [
            {"kind": "risk", "title": "Blockers", "guidance": "What blocks people."},
            {"kind": "discussion_point", "title": "Updates"},
        ],
    }
    edited = await client.patch(
        f"/api/templates/{custom['id']}",
        json={"name": "My stand-up", "definition": definition},
        headers=auth,
    )
    assert edited.status_code == 200
    body = edited.json()
    assert body["id"] == custom["id"]  # the id stays when renamed
    assert (body["name"], body["version"]) == ("My stand-up", 2)
    assert [s["title"] for s in body["definition"]["sections"]] == ["Blockers", "Updates"]

    bad = [
        {"definition": {**definition, "sections": []}},
        {"definition": {**definition, "sections": [definition["sections"][0]] * 2}},
        {"name": ""},
        {"is_builtin": True},
    ]
    for patch in bad:
        response = await client.patch(f"/api/templates/{custom['id']}", json=patch, headers=auth)
        assert response.status_code == 422, patch

    for method in ("patch", "delete"):
        builtin = await client.request(
            method.upper(), "/api/templates/standup", json={"name": "x"}, headers=auth
        )
        assert builtin.status_code == 409, method
    missing = await client.post("/api/templates", json={"from_id": "nope"}, headers=auth)
    assert missing.status_code == 404


async def test_deleting_a_template_falls_back_to_general(
    client: httpx.AsyncClient, auth: Auth
) -> None:
    custom = (
        await client.post(
            "/api/templates", json={"from_id": "general", "name": "Board"}, headers=auth
        )
    ).json()
    await client.patch("/api/settings", json={"default_template_id": custom["id"]}, headers=auth)
    meeting = (
        await client.post("/api/meetings", json={"template_id": custom["id"]}, headers=auth)
    ).json()
    shown = (await client.get(f"/api/meetings/{meeting['id']}/template", headers=auth)).json()
    assert shown["name"] == "Board"

    assert (await client.delete(f"/api/templates/{custom['id']}", headers=auth)).status_code == 204
    detail = (await client.get(f"/api/meetings/{meeting['id']}", headers=auth)).json()
    assert (detail["template_id"], detail["template_name"]) == ("general", "General meeting")
    settings = (await client.get("/api/settings", headers=auth)).json()
    assert settings["values"]["default_template_id"] == "general"
    gone = await client.get(f"/api/templates/{custom['id']}", headers=auth)
    assert gone.status_code == 404


async def test_definition_round_trips(svc: Services) -> None:
    custom = await svc.templates.duplicate(TemplateDuplicate(from_id="job_interview"))
    definition = TemplateDefinition(
        summary_guidance="Short.",
        sections=[TemplateSection(kind=NoteKind.FOLLOW_UP, title="Later", guidance="x")],
    )
    await svc.templates.update(custom.id, TemplatePatch(definition=definition))
    assert (await svc.templates.get(custom.id)).definition == definition
    listed = [t.id for t in await svc.templates.list()]
    assert listed[0] == "general"
    assert listed[-1] == custom.id  # custom templates after the built-ins
