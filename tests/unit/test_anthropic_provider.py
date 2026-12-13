"""The Anthropic provider: request shape, usage, refusals and error mapping."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import pytest

from stenivo.llm import anthropic_provider
from stenivo.llm.anthropic_provider import AnthropicProvider, map_error
from stenivo.llm.base import (
    AuthError,
    BadOutputError,
    BadRequestError,
    NotConfiguredError,
    RateLimitedError,
    UnavailableError,
)
from stenivo.notes.schemas import NotesDelta


class FakeMessages:
    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self.response = response
        self.error = error
        self.kwargs: dict[str, Any] = {}

    async def parse(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        if self.error:
            raise self.error
        return self.response


def provider_with(messages: FakeMessages, monkeypatch: pytest.MonkeyPatch) -> AnthropicProvider:
    monkeypatch.setattr(
        anthropic_provider.anthropic,
        "AsyncAnthropic",
        lambda **_kw: SimpleNamespace(messages=messages),
    )
    return AnthropicProvider(lambda: "sk-test-key")


def response(stop_reason: str = "end_turn", parsed: Any = None) -> SimpleNamespace:
    return SimpleNamespace(
        stop_reason=stop_reason,
        parsed_output=parsed,
        usage=SimpleNamespace(
            input_tokens=1200,
            output_tokens=300,
            cache_read_input_tokens=900,
            cache_creation_input_tokens=None,
        ),
    )


async def call(provider: AnthropicProvider) -> Any:
    return await provider.parse(
        model="claude-opus-5-5",
        system="SYSTEM",
        user="USER",
        output_type=NotesDelta,
        max_tokens=1000,
    )


async def test_caches_the_system_prompt_and_reports_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delta = NotesDelta(rolling_summary="ok")
    messages = FakeMessages(response(parsed=delta))
    result = await call(provider_with(messages, monkeypatch))
    assert result.output == delta
    assert result.usage.cache_read_tokens == 900
    assert messages.kwargs["system"] == [
        {"type": "text", "text": "SYSTEM", "cache_control": {"type": "ephemeral"}}
    ]
    assert messages.kwargs["messages"] == [{"role": "user", "content": "USER"}]
    assert messages.kwargs["output_format"] is NotesDelta
    assert messages.kwargs["model"] == "claude-opus-5-5"


async def test_context_goes_first_and_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    messages = FakeMessages(response(parsed=NotesDelta(rolling_summary="ok")))
    await provider_with(messages, monkeypatch).parse(
        model="claude-opus-5-5",
        system="SYSTEM",
        context="TRANSCRIPT",
        user="QUESTION",
        output_type=NotesDelta,
        max_tokens=1000,
    )
    assert messages.kwargs["messages"] == [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "TRANSCRIPT", "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": "QUESTION"},
            ],
        }
    ]


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
async def test_unusable_answers_are_bad_output(stop: str, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(BadOutputError) as info:
        await call(provider_with(FakeMessages(response(stop)), monkeypatch))
    assert info.value.usage.output_tokens == 300  # still billed, still recorded


async def test_missing_key_is_not_configured() -> None:
    with pytest.raises(NotConfiguredError):
        await call(AnthropicProvider(lambda: None))


async def test_aclose_closes_the_client_and_a_later_call_opens_a_new_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clients: list[SimpleNamespace] = []

    def make(**_kw: Any) -> SimpleNamespace:
        ok = response(parsed=NotesDelta(rolling_summary="ok"))
        client = SimpleNamespace(messages=FakeMessages(ok), closed=False)

        async def close() -> None:
            client.closed = True

        client.close = close
        clients.append(client)
        return client

    monkeypatch.setattr(anthropic_provider.anthropic, "AsyncAnthropic", make)
    provider = AnthropicProvider(lambda: "sk-test-key")
    await provider.aclose()  # nothing open yet: no-op
    await call(provider)
    await provider.aclose()
    assert clients[0].closed
    await call(provider)
    assert len(clients) == 2
    assert not clients[1].closed


def _status_error(cls: type[anthropic.APIStatusError], code: int) -> anthropic.APIStatusError:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls("boom", response=httpx2.Response(code, request=request), body=None)


@pytest.mark.parametrize(
    ("error", "expected", "retryable"),
    [
        (_status_error(anthropic.AuthenticationError, 401), AuthError, False),
        (_status_error(anthropic.RateLimitError, 429), RateLimitedError, True),
        (_status_error(anthropic.InternalServerError, 500), UnavailableError, True),
        (_status_error(anthropic.NotFoundError, 404), BadRequestError, False),
        (_status_error(anthropic.BadRequestError, 400), BadRequestError, False),
        (
            anthropic.APIConnectionError(
                request=httpx2.Request("POST", "https://api.anthropic.com")
            ),
            UnavailableError,
            True,
        ),
    ],
)
def test_error_mapping(error: anthropic.APIError, expected: type, retryable: bool) -> None:
    mapped = map_error(error)
    assert isinstance(mapped, expected)
    assert mapped.retryable is retryable
    assert "boom" not in str(mapped)  # SDK messages can echo request details
