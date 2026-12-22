"""Local models through Ollama's HTTP API on loopback (M22, D62 to D64).

The user installs Ollama and pulls a model; Stenivo only talks to it on this
Mac (``UserSettings.ollama_url`` is loopback-only). Structured output uses
Ollama's ``format`` with the JSON schema of the same Pydantic model the
Anthropic provider gets, and the answer is validated with that model. There
is no cloud fallback: a failure surfaces as a typed ``ProviderError``.

A client is opened per call: calls are local, and nothing is left open when
the event loop ends. Prompt and response content is never logged.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from typing import Any

import httpx2
from pydantic import BaseModel, ConfigDict, ValidationError

from stenivo.llm.base import (
    BadOutputError,
    BadRequestError,
    LLMResult,
    NotConfiguredError,
    ProviderError,
    UnavailableError,
    Usage,
)

TIMEOUT_SECONDS = 900.0  # a laptop model reading a long transcript is slow
CONNECT_SECONDS = 5.0
LIST_TIMEOUT_SECONDS = 10.0
# The context window is sized per call (D64): Ollama's default is small and it
# silently drops the start of a longer prompt.
MIN_NUM_CTX = 8192
MAX_NUM_CTX = 131_072
CTX_STEP = 4096
CHARS_PER_TOKEN = 3  # conservative: overestimating only costs memory
ATTEMPTS = 2  # one retry when the answer doesn't match the schema

NOT_RUNNING = "Ollama isn't running on this Mac. Start it, or choose Claude in Settings."
NO_MODEL = "Choose a local model in Settings, under AI notes."
MISSING_MODEL = "Ollama doesn't have this model. Pull it, or choose another in Settings."
TOO_SLOW = "The local model took too long to answer."
UNREADABLE = "Ollama sent an answer Stenivo can't read."


class _Message(BaseModel):
    content: str = ""


class _ChatReply(BaseModel):
    message: _Message | None = None
    done_reason: str | None = None
    prompt_eval_count: int = 0
    eval_count: int = 0


class _Details(BaseModel):
    parameter_size: str | None = None


class _Tag(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    size: int | None = None
    details: _Details | None = None


class _Tags(BaseModel):
    models: list[object] = []


@dataclass(frozen=True)
class LocalModel:
    name: str
    size_bytes: int | None
    parameter_size: str | None


def context_tokens(*texts: str, max_tokens: int) -> int:
    """A context window that fits the prompt and the answer, in CTX_STEP steps."""
    prompt = math.ceil(sum(len(t) for t in texts) / CHARS_PER_TOKEN)
    needed = prompt + max_tokens
    rounded = math.ceil(needed / CTX_STEP) * CTX_STEP
    return max(MIN_NUM_CTX, min(MAX_NUM_CTX, rounded))


def strict_schema(output_type: type[BaseModel]) -> dict[str, Any]:
    """The model's JSON schema with every property required.

    Fields with a default are optional in Pydantic's schema, and a small model
    takes that as leave to skip them: it answers with a summary and no notes.
    Required, it must write each list (possibly empty) and each null.
    """
    schema = output_type.model_json_schema()
    for part in (schema, *schema.get("$defs", {}).values()):
        if "properties" in part:
            part["required"] = list(part["properties"])
    return schema


class OllamaProvider:
    name = "ollama"
    is_local = True

    def __init__(
        self,
        base_url: str,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
        timeout: float = TIMEOUT_SECONDS,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._transport = transport
        self._timeout = timeout

    def _client(self, timeout: float) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(
            base_url=self._base_url,
            transport=self._transport,
            timeout=httpx2.Timeout(timeout, connect=CONNECT_SECONDS),
            # Never pick up a proxy from the environment: the request must stay on loopback.
            trust_env=False,
        )

    async def list_models(self) -> list[LocalModel]:
        """The models Ollama has pulled, by name."""
        async with self._client(LIST_TIMEOUT_SECONDS) as client:
            tags = _read(_Tags, await self._request(client, "GET", "/api/tags"))
        models: list[LocalModel] = []
        for raw in tags.models:
            try:
                tag = _Tag.model_validate(raw)
            except ValidationError:
                continue  # an entry this version doesn't understand
            models.append(
                LocalModel(
                    name=tag.name,
                    size_bytes=tag.size,
                    parameter_size=tag.details.parameter_size if tag.details else None,
                )
            )
        return sorted(models, key=lambda m: m.name)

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
        if not model:
            raise NotConfiguredError(NO_MODEL)
        schema = strict_schema(output_type)
        # Repeated data first, then the question, as with Claude; one user turn.
        content = f"{context}\n\n{user}" if context else user
        body: dict[str, object] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
            "stream": False,
            # Thinking counts against num_predict: left on, a model can spend the
            # whole budget on it and never answer.
            "think": False,
            "format": schema,
            "options": {
                "num_ctx": context_tokens(
                    system, content, json.dumps(schema), max_tokens=max_tokens
                ),
                "num_predict": max_tokens,
                "temperature": 0,
            },
        }
        started = time.monotonic()
        usage = Usage()
        async with self._client(self._timeout) as client:
            for _ in range(ATTEMPTS):
                raw = await self._request(client, "POST", "/api/chat", body, usage=usage)
                reply = _read(_ChatReply, raw, usage=usage)
                usage = Usage(
                    input_tokens=usage.input_tokens + reply.prompt_eval_count,
                    output_tokens=usage.output_tokens + reply.eval_count,
                )
                if reply.done_reason == "length":
                    raise BadOutputError("The local model's answer was cut off", usage=usage)
                text = reply.message.content if reply.message else ""
                if not text.strip():
                    continue
                try:
                    output = output_type.model_validate_json(text)
                except ValidationError:
                    continue  # one retry: small models sometimes stray from the schema
                latency_ms = round((time.monotonic() - started) * 1000)
                return LLMResult(output=output, model=model, usage=usage, latency_ms=latency_ms)
        raise BadOutputError("The local model's answer did not match the notes format", usage=usage)

    async def _request(
        self,
        client: httpx2.AsyncClient,
        method: str,
        path: str,
        body: dict[str, object] | None = None,
        *,
        usage: Usage | None = None,
    ) -> object:
        try:
            response = await client.request(method, path, json=body)
        except httpx2.ConnectError as exc:
            raise UnavailableError(NOT_RUNNING, usage=usage) from exc
        except httpx2.TimeoutException as exc:
            raise UnavailableError(TOO_SLOW, usage=usage) from exc
        except httpx2.HTTPError as exc:
            raise UnavailableError("Can't reach Ollama on this Mac.", usage=usage) from exc
        if response.status_code >= 400:
            raise map_status(response.status_code, usage=usage)
        try:
            return response.json()
        except ValueError as exc:
            raise BadOutputError(UNREADABLE, usage=usage) from exc


def map_status(status: int, *, usage: Usage | None = None) -> ProviderError:
    """Translate Ollama's HTTP status into the provider-neutral hierarchy."""
    if status == 404:
        return NotConfiguredError(MISSING_MODEL, usage=usage)
    if status >= 500 or status in (408, 429):
        return UnavailableError("Ollama couldn't answer; notes will retry.", usage=usage)
    return BadRequestError(f"Ollama rejected the request ({status}).", usage=usage)


def _read[M: BaseModel](kind: type[M], data: object, *, usage: Usage | None = None) -> M:
    try:
        return kind.model_validate(data)
    except ValidationError as exc:
        raise BadOutputError(UNREADABLE, usage=usage) from exc
