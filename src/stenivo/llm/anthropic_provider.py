"""Claude via the official Anthropic SDK (structured outputs + prompt caching).

The API key is read from ``Credentials`` on every call, so saving a new key in
Settings takes effect without a restart. The client is rebuilt only when the
key changes. Prompt and response content is never logged.
"""

from __future__ import annotations

import time
from collections.abc import Callable

import anthropic
from anthropic.types import TextBlockParam
from pydantic import BaseModel, ValidationError

from stenivo.llm.base import (
    AuthError,
    BadOutputError,
    BadRequestError,
    LLMResult,
    NotConfiguredError,
    ProviderError,
    RateLimitedError,
    UnavailableError,
    Usage,
)

TIMEOUT_SECONDS = 300.0  # the post-meeting call reads a whole transcript
SDK_RETRIES = 2  # the SDK retries connection errors, 408/409/429 and 5xx with backoff


class AnthropicProvider:
    name = "anthropic"
    is_local = False

    def __init__(self, api_key: Callable[[], str | None]) -> None:
        self._api_key = api_key
        self._client: anthropic.AsyncAnthropic | None = None
        self._client_key: str | None = None

    def _client_for_key(self) -> anthropic.AsyncAnthropic:
        key = self._api_key()
        if not key:
            raise NotConfiguredError("Add an Anthropic API key to turn on AI notes.")
        if self._client is None or key != self._client_key:
            self._client = anthropic.AsyncAnthropic(
                api_key=key, timeout=TIMEOUT_SECONDS, max_retries=SDK_RETRIES
            )
            self._client_key = key
        return self._client

    async def aclose(self) -> None:
        """Close the HTTP client; a later call opens a new one.

        Callers whose event loop ends before the provider is collected (tests,
        scripts) must call this, or the open connections are closed on a dead
        loop and warn.
        """
        client, self._client, self._client_key = self._client, None, None
        if client is not None:
            await client.close()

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
        client = self._client_for_key()
        content: str | list[TextBlockParam] = user
        if context:
            # Repeated data first and cached; only the question after it changes.
            content = [
                {"type": "text", "text": context, "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": user},
            ]
        started = time.monotonic()
        try:
            response = await client.messages.parse(
                model=model,
                max_tokens=max_tokens,
                # Stable system prompt first, marked for caching.
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": content}],
                output_format=output_type,
            )
        except ValidationError as exc:
            raise BadOutputError("The model's answer did not match the notes format") from exc
        except anthropic.APIError as exc:
            raise map_error(exc) from exc
        latency_ms = round((time.monotonic() - started) * 1000)
        raw = response.usage
        usage = Usage(
            input_tokens=raw.input_tokens,
            output_tokens=raw.output_tokens,
            cache_read_tokens=raw.cache_read_input_tokens or 0,
            cache_write_tokens=raw.cache_creation_input_tokens or 0,
        )
        if response.stop_reason == "refusal":
            raise BadOutputError("The model declined to write notes for this part", usage=usage)
        if response.stop_reason == "max_tokens":
            raise BadOutputError("The notes answer was cut off", usage=usage)
        parsed = response.parsed_output
        if parsed is None:
            raise BadOutputError("The model returned no notes", usage=usage)
        return LLMResult(output=parsed, model=model, usage=usage, latency_ms=latency_ms)


def map_error(exc: anthropic.APIError) -> ProviderError:
    """Translate SDK errors into the provider-neutral hierarchy."""
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return AuthError("The Anthropic API key was rejected. Check it in Settings.")
    if isinstance(exc, anthropic.RateLimitError):
        return RateLimitedError("Anthropic rate limit reached; notes will retry shortly.")
    if isinstance(exc, anthropic.APIConnectionError):  # includes timeouts
        return UnavailableError("Can't reach Anthropic; notes will retry.")
    if isinstance(exc, anthropic.APIStatusError):
        if exc.status_code >= 500 or exc.status_code in (408, 409, 529):
            return UnavailableError("Anthropic is unavailable; notes will retry.")
        if isinstance(exc, anthropic.NotFoundError):
            return BadRequestError("The configured model was not found. Check Settings.")
        return BadRequestError(f"Anthropic rejected the request ({exc.status_code}).")
    return UnavailableError("Anthropic request failed; notes will retry.")
