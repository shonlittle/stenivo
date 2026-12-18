"""Providers for tests and demos. No network.

``ScriptedLLMProvider`` replays recorded outputs (or raises recorded errors)
and keeps every request for assertions. ``DemoLLMProvider`` writes simple,
evidence-linked notes from the transcript window, and a placeholder summary
after the meeting, so the UI can be shown without an API key
(``STENIVO_LLM_PROVIDER=fake``).
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, cast

from pydantic import BaseModel

from stenivo.chat.schemas import ChatAnswer, LibraryAnswer, SearchPlan
from stenivo.domain.enums import NoteKind
from stenivo.llm.base import LLMResult, ProviderError, Usage
from stenivo.notes.schemas import (
    ChunkDigest,
    FinalNotes,
    FollowupDraft,
    NewItem,
    NotesDelta,
    PrepBriefDraft,
    PrepPoint,
    TopicTag,
    TopicTags,
)

Step = BaseModel | ProviderError | Callable[[str, str], BaseModel]


@dataclass(frozen=True)
class Request:
    model: str
    system: str
    user: str
    max_tokens: int
    context: str = ""


class ScriptedLLMProvider:
    name = "fake"
    is_local = True

    def __init__(self, steps: Sequence[Step] = (), *, latency_s: float = 0.0) -> None:
        self._steps = list(steps)
        self.latency_s = latency_s  # tests may change it mid-test
        self.requests: list[Request] = []

    def push(self, *steps: Step) -> None:
        self._steps.extend(steps)

    async def parse[T: BaseModel](
        self,
        *,
        model: str,
        system: str,
        user: str,
        output_type: type[T],
        max_tokens: int,
        context: str = "",
    ) -> LLMResult[T]:
        self.requests.append(Request(model, system, user, max_tokens, context))
        if self.latency_s:
            await asyncio.sleep(self.latency_s)
        if not self._steps:
            raise AssertionError("ScriptedLLMProvider ran out of scripted outputs")
        step = self._steps.pop(0)
        if isinstance(step, ProviderError):
            raise step
        output = step if isinstance(step, BaseModel) else step(system, context + user)
        return LLMResult(
            output=output_type.model_validate(output.model_dump()),
            model=model,
            usage=Usage(input_tokens=len(user) // 4, output_tokens=200, cache_read_tokens=900),
            latency_ms=round(self.latency_s * 1000),
        )


_LINE = re.compile(r"^\[seg:(\d+) (\d\d:\d\d:\d\d) ([^\]]*)\] (.*)$", re.MULTILINE)
_QUESTION = re.compile(r"<question>\n(.*?)\n</question>", re.DOTALL)
_MEETING = re.compile(r"<meeting>\n(.*?)\n</meeting>", re.DOTALL)
_TITLE = re.compile(r"^Title: (.*)$", re.MULTILINE)
_NOTES = re.compile(r"<notes>\n(.*?)\n</notes>", re.DOTALL)
_EARLIER = re.compile(r"<earlier_meetings>\n(.*?)\n</earlier_meetings>", re.DOTALL)
_TOPICS = re.compile(r"<topics_in_use>\n(.*?)\n</topics_in_use>", re.DOTALL)
_WORD = re.compile(r"[^\W\d_]{4,}")
_DEMO_SKIP = {"demo", "meeting", "with", "from", "about", "weekly", "sync", "call", "review"}


_DEMO_KINDS = (
    (NoteKind.DISCUSSION_POINT, "discussion point"),
    (NoteKind.DECISION, "decision"),
    (NoteKind.ACTION_ITEM, "action item"),
    (NoteKind.OPEN_QUESTION, "open question"),
    (NoteKind.RISK, "risk"),
    (NoteKind.FOLLOW_UP, "follow-up"),
)


class DemoLLMProvider:
    """One note per pass (rotating through kinds), citing the window. Clearly not real AI."""

    name = "fake"
    is_local = True

    async def parse[T: BaseModel](
        self,
        *,
        model: str,
        system: str,
        user: str,
        output_type: type[T],
        max_tokens: int,
        context: str = "",
    ) -> LLMResult[T]:
        if output_type is FollowupDraft:
            return await self._followup(user, output_type)
        if output_type is PrepBriefDraft:
            return await self._prep(user, output_type)
        if output_type is TopicTags:
            return await self._topics(user, output_type)
        if output_type is ChatAnswer:
            return await self._chat(context, output_type)
        if output_type is SearchPlan:
            return await self._plan(user, output_type)
        if output_type is LibraryAnswer:
            return await self._library(user, output_type)
        lines = _LINE.findall(user)
        if output_type is FinalNotes or output_type is ChunkDigest:
            return await self._final(user, lines, output_type)
        if output_type is not NotesDelta or not lines:
            raise ProviderError("The demo provider only writes incremental notes")
        ids = [int(seg_id) for seg_id, *_ in lines]
        first_time, last_time = lines[0][1], lines[-1][1]
        speakers = sorted({speaker for _, _, speaker, _ in lines})
        kind, label = _DEMO_KINDS[user.count('"id":"n') % len(_DEMO_KINDS)]
        delta = NotesDelta(
            rolling_summary=f"Demo notes: transcript up to {last_time} has been read.",
            add=[
                NewItem(
                    kind=kind,
                    text=f"Demo {label}: {len(lines)} lines from {', '.join(speakers)} "
                    f"between {first_time} and {last_time}.",
                    evidence=ids,
                )
            ],
        )
        await asyncio.sleep(0.2)
        return LLMResult(
            output=output_type.model_validate(delta.model_dump()),
            model="demo",
            usage=Usage(input_tokens=len(user) // 4, output_tokens=60),
            latency_ms=200,
        )

    async def _chat[T: BaseModel](self, context: str, output_type: type[T]) -> LLMResult[T]:
        """Cite the first and last lines, so the citation links can be tried."""
        lines = _LINE.findall(context)
        ids = [int(lines[0][0]), int(lines[-1][0])] if lines else []
        answer = ChatAnswer(
            answer=(
                f"Demo answer: this meeting has {len(lines)} transcript lines, from "
                f"{lines[0][1]} to {lines[-1][1]}. A real answer needs an Anthropic API key."
                if lines
                else "Demo answer: there is no transcript yet."
            ),
            evidence=sorted(set(ids)),
            not_in_meeting=not lines,
        )
        await asyncio.sleep(0.2)
        return LLMResult(
            output=output_type.model_validate(answer.model_dump()),
            model="demo",
            usage=Usage(input_tokens=len(context) // 4, output_tokens=40),
            latency_ms=200,
        )

    async def _plan[T: BaseModel](self, user: str, output_type: type[T]) -> LLMResult[T]:
        """Search for the question as asked, so the demo finds lines that share its words."""
        found = _QUESTION.search(user)
        plan = SearchPlan(queries=[found.group(1)] if found else [], date_from=None, date_to=None)
        return LLMResult(
            output=output_type.model_validate(plan.model_dump()),
            model="demo",
            usage=Usage(input_tokens=len(user) // 4, output_tokens=20),
            latency_ms=0,
        )

    async def _library[T: BaseModel](self, user: str, output_type: type[T]) -> LLMResult[T]:
        """Cite the first line shown from each of up to three meetings."""
        firsts: list[int] = []
        titles: list[str] = []
        for block in _MEETING.findall(user):
            lines = _LINE.findall(block)
            title = _TITLE.search(block)
            if lines and title:
                firsts.append(int(lines[0][0]))
                titles.append(title.group(1))
        answer = LibraryAnswer(
            answer=(
                f"Demo answer: matching lines were found in {len(titles)} meeting(s), "
                f"including {', '.join(titles[:3])}. A real answer needs an Anthropic API key."
            ),
            evidence=firsts[:3],
            not_found=not firsts,
        )
        await asyncio.sleep(0.2)
        return LLMResult(
            output=output_type.model_validate(answer.model_dump()),
            model="demo",
            usage=Usage(input_tokens=len(user) // 4, output_tokens=40),
            latency_ms=200,
        )

    async def _prep[T: BaseModel](self, user: str, output_type: type[T]) -> LLMResult[T]:
        """Open action items and decisions from the earlier meetings, as the notes have them."""
        found = _EARLIER.search(user)
        meetings = cast(list[dict[str, Any]], json.loads(found.group(1)) if found else [])
        points: list[PrepPoint] = []
        for meeting in meetings:
            for note in cast(list[dict[str, str]], meeting.get("notes", [])):
                kind, status = note.get("kind"), note.get("status")
                if kind == "action_item" and status in (None, "open"):
                    owner = f" ({note['owner']})" if note.get("owner") else ""
                    text = f"Check on: {note['text']}{owner}"
                elif kind == "decision":
                    text = f"Decided last time: {note['text']}"
                else:
                    continue
                points.append(PrepPoint(text=text, meetings=[meeting["ref"]], notes=[note["id"]]))
        brief = PrepBriefDraft(
            points=points[:4]
            or [PrepPoint(text="Demo brief: nothing open to pick up.", meetings=["m1"], notes=[])],
            agenda=["Open action items", "Anything new"],
        )
        await asyncio.sleep(0.2)
        return LLMResult(
            output=output_type.model_validate(brief.model_dump()),
            model="demo",
            usage=Usage(input_tokens=len(user) // 4, output_tokens=80),
            latency_ms=200,
        )

    async def _topics[T: BaseModel](self, user: str, output_type: type[T]) -> LLMResult[T]:
        """One topic: a listed one whose name the meeting mentions, else a word of the title."""
        listed = _TOPICS.search(user)
        known = cast(list[dict[str, str]], json.loads(listed.group(1)) if listed else [])
        found_title = _TITLE.search(user)
        title = found_title.group(1) if found_title else ""
        found = _NOTES.search(user)
        notes = cast(list[dict[str, str]], json.loads(found.group(1)) if found else [])
        text = " ".join([title, *(n.get("text", "") for n in notes)]).casefold()
        cite = [notes[0]["id"]] if notes else []
        reuse = next((t for t in known if t["name"].casefold() in text), None)
        if reuse is not None:
            tag = TopicTag(ref=reuse["ref"], name=reuse["name"], description="", notes=cite)
        else:
            words = [w for w in _WORD.findall(title) if w.casefold() not in _DEMO_SKIP]
            tag = TopicTag(
                ref=None,
                name=words[0].capitalize() if words else "Demo topic",
                description="Demo topic taken from the meeting title. Real topics need an API key.",
                notes=cite,
            )
        await asyncio.sleep(0.1)
        return LLMResult(
            output=output_type.model_validate(TopicTags(topics=[tag]).model_dump()),
            model="demo",
            usage=Usage(input_tokens=len(user) // 4, output_tokens=40),
            latency_ms=100,
        )

    async def _followup[T: BaseModel](self, user: str, output_type: type[T]) -> LLMResult[T]:
        """A plain draft listing the notes as they are; owners only as the notes have them."""
        title = (_TITLE.search(user) or [None, "the meeting"])[1]
        notes_match = _NOTES.search(user)
        notes = cast(list[dict[str, str]], json.loads(notes_match.group(1)) if notes_match else [])
        lines = ["Hi all,", "", f"Thanks for joining {title}. This is a demo follow-up.", ""]
        people: list[str] = []
        for heading, kind in (("Decisions", "decision"), ("Action items", "action_item")):
            rows = [n for n in notes if n.get("kind") == kind and n.get("status") != "done"]
            if not rows:
                continue
            lines.append(f"{heading}:")
            for note in rows:
                extra = [v for v in (note.get("owner"), note.get("due_said")) if v]
                lines.append(f"- {note['text']}" + (f" ({', '.join(extra)})" if extra else ""))
                if note.get("owner"):
                    people.append(note["owner"])
            lines.append("")
        lines.append("A real draft needs an Anthropic API key.")
        draft = FollowupDraft(subject=f"Follow-up: {title}", body="\n".join(lines), people=people)
        await asyncio.sleep(0.2)
        return LLMResult(
            output=output_type.model_validate(draft.model_dump()),
            model="demo",
            usage=Usage(input_tokens=len(user) // 4, output_tokens=120),
            latency_ms=200,
        )

    async def _final[T: BaseModel](
        self, user: str, lines: list[tuple[str, str, str, str]], output_type: type[T]
    ) -> LLMResult[T]:
        if lines:
            speakers = ", ".join(sorted({speaker for _, _, speaker, _ in lines}))
            text = (
                f"Demo summary: {len(lines)} transcript lines from {speakers} "
                f"between {lines[0][1]} and {lines[-1][1]}. A real summary needs an "
                "Anthropic API key."
            )
        else:
            text = "Demo summary of the condensed parts. A real summary needs an API key."
        # One action item, so the Action items page has something to show in the
        # demo. No owner or deadline: the synthetic transcript states neither, and
        # validation would drop them anyway (no invented facts).
        task = (
            [
                NewItem(
                    kind=NoteKind.ACTION_ITEM,
                    text="Demo action item: share these notes with the team.",
                    evidence=[int(lines[-1][0])],
                )
            ]
            if lines
            else []
        )
        output: BaseModel = (
            FinalNotes(executive_summary=text, add=task)
            if output_type is FinalNotes
            else ChunkDigest(summary=text)
        )
        await asyncio.sleep(0.2)
        return LLMResult(
            output=output_type.model_validate(output.model_dump()),
            model="demo",
            usage=Usage(input_tokens=len(user) // 4, output_tokens=80),
            latency_ms=200,
        )
