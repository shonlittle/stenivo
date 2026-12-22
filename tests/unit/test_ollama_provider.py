"""The Ollama provider: request shape, context sizing, retries and error mapping."""

from __future__ import annotations

import json
from typing import Any

import httpx2
import pytest

from stenivo.llm.base import (
    BadOutputError,
    BadRequestError,
    NotConfiguredError,
    UnavailableError,
)
from stenivo.llm.ollama_provider import (
    MAX_NUM_CTX,
    MIN_NUM_CTX,
    NOT_RUNNING,
    OllamaProvider,
    context_tokens,
    map_status,
    strict_schema,
)
from stenivo.notes.schemas import NotesDelta

URL = "http://127.0.0.1:11434"
GOOD = json.dumps({"rolling_summary": "Talked about the plan.", "add": []})


class Server:
    """A scripted Ollama: answers in order and remembers each request."""

    def __init__(self, *answers: httpx2.Response | Exception) -> None:
        self.answers = list(answers)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def body(self, i: int = 0) -> dict[str, Any]:
        return json.loads(self.requests[i].content)


def chat(content: str = GOOD, **extra: Any) -> httpx2.Response:
    data = {
        "message": {"role": "assistant", "content": content},
        "done": True,
        "done_reason": "stop",
        "prompt_eval_count": 1000,
        "eval_count": 200,
        **extra,
    }
    return httpx2.Response(200, json=data)


def provider(server: Server) -> OllamaProvider:
    return OllamaProvider(URL + "/", transport=httpx2.MockTransport(server))


async def call(p: OllamaProvider, *, model: str = "qwen3:8b", context: str = "") -> Any:
    return await p.parse(
        model=model,
        system="SYSTEM",
        user="USER",
        output_type=NotesDelta,
        max_tokens=4000,
        context=context,
    )


async def test_sends_schema_messages_and_options() -> None:
    server = Server(chat())
    result = await call(provider(server), context="TRANSCRIPT")

    request = server.requests[0]
    assert str(request.url) == f"{URL}/api/chat"
    body = server.body()
    assert body["model"] == "qwen3:8b"
    assert body["stream"] is False
    assert body["think"] is False
    assert body["format"] == strict_schema(NotesDelta)
    assert body["messages"] == [
        {"role": "system", "content": "SYSTEM"},
        {"role": "user", "content": "TRANSCRIPT\n\nUSER"},
    ]
    options = body["options"]
    assert options["num_predict"] == 4000
    assert options["temperature"] == 0
    assert options["num_ctx"] >= MIN_NUM_CTX
    assert result.output.rolling_summary == "Talked about the plan."
    assert result.model == "qwen3:8b"
    assert result.usage.input_tokens == 1000
    assert result.usage.output_tokens == 200
    assert result.latency_ms >= 0


async def test_without_context_the_user_message_is_alone() -> None:
    server = Server(chat())
    await call(provider(server))
    assert server.body()["messages"][1] == {"role": "user", "content": "USER"}


def test_context_grows_with_the_prompt_and_is_capped() -> None:
    assert context_tokens("short", max_tokens=1000) == MIN_NUM_CTX
    long = "x" * 90_000  # ~30k tokens
    sized = context_tokens(long, max_tokens=4000)
    assert sized >= 34_000
    assert sized % 4096 == 0
    assert context_tokens("x" * 2_000_000, max_tokens=4000) == MAX_NUM_CTX


async def test_long_transcript_raises_num_ctx() -> None:
    server = Server(chat())
    await call(provider(server), context="word " * 40_000)
    assert server.body()["options"]["num_ctx"] > MIN_NUM_CTX


async def test_invalid_answer_is_retried_once() -> None:
    server = Server(chat("not json"), chat())
    result = await call(provider(server))
    assert len(server.requests) == 2
    assert result.usage.input_tokens == 2000  # both attempts are counted


async def test_invalid_twice_is_bad_output_with_usage() -> None:
    server = Server(chat('{"wrong": 1}'), chat(""))
    with pytest.raises(BadOutputError) as info:
        await call(provider(server))
    assert info.value.usage.output_tokens == 400


async def test_cut_off_answer_is_bad_output() -> None:
    server = Server(chat('{"rolling_summary": "Tal', done_reason="length"))
    with pytest.raises(BadOutputError, match="cut off"):
        await call(provider(server))
    assert len(server.requests) == 1


async def test_no_model_chosen() -> None:
    server = Server()
    with pytest.raises(NotConfiguredError):
        await call(provider(server), model="")
    assert server.requests == []


async def test_not_running() -> None:
    server = Server(httpx2.ConnectError("refused"))
    with pytest.raises(UnavailableError, match="isn't running"):
        await call(provider(server))


async def test_timeout() -> None:
    server = Server(httpx2.ReadTimeout("slow"))
    with pytest.raises(UnavailableError, match="too long"):
        await call(provider(server))


async def test_missing_model() -> None:
    server = Server(httpx2.Response(404, json={"error": "model 'x' not found"}))
    with pytest.raises(NotConfiguredError, match="doesn't have this model"):
        await call(provider(server))


async def test_unreadable_body() -> None:
    server = Server(httpx2.Response(200, content=b"<html>"))
    with pytest.raises(BadOutputError):
        await call(provider(server))


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (404, NotConfiguredError),
        (500, UnavailableError),
        (503, UnavailableError),
        (429, UnavailableError),
        (400, BadRequestError),
    ],
)
def test_status_mapping(status: int, error: type[Exception]) -> None:
    assert isinstance(map_status(status), error)


async def test_lists_models_by_name() -> None:
    tags = {
        "models": [
            {"name": "qwen3:8b", "size": 5_200_000_000, "details": {"parameter_size": "8.2B"}},
            {"name": "llama3.2:latest", "size": 2_000_000_000, "details": {}},
            {"nope": True},
        ]
    }
    server = Server(httpx2.Response(200, json=tags))
    models = await provider(server).list_models()
    assert str(server.requests[0].url) == f"{URL}/api/tags"
    assert [m.name for m in models] == ["llama3.2:latest", "qwen3:8b"]
    assert models[1].parameter_size == "8.2B"
    assert models[0].parameter_size is None
    assert models[1].size_bytes == 5_200_000_000


async def test_listing_when_not_running() -> None:
    server = Server(httpx2.ConnectError("refused"))
    with pytest.raises(UnavailableError) as info:
        await provider(server).list_models()
    assert str(info.value) == NOT_RUNNING


def test_is_local() -> None:
    assert OllamaProvider.is_local is True
    assert OllamaProvider.name == "ollama"


def test_strict_schema_requires_every_property() -> None:
    schema = strict_schema(NotesDelta)
    assert schema["required"] == ["rolling_summary", "add", "update", "resolve"]
    new_item = schema["$defs"]["NewItem"]
    assert set(new_item["required"]) == set(new_item["properties"])
    # Still nullable: an owner that wasn't said is written as null, not invented.
    assert {"type": "null"} in new_item["properties"]["owner"]["anyOf"]
    # The model's own schema, which Claude gets, is unchanged.
    assert NotesDelta.model_json_schema()["required"] == ["rolling_summary"]
