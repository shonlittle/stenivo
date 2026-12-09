"""The language-model provider contract.

Engines depend on this Protocol only; the Anthropic implementation and the
fakes are injected in ``services.py``. Every provider failure is mapped to a
typed ``ProviderError`` so callers decide on retry without knowing the SDK.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass(frozen=True)
class LLMResult[T: BaseModel]:
    output: T
    model: str
    usage: Usage
    latency_ms: int


class ProviderError(Exception):
    """Base for provider failures. ``retryable`` says whether trying later can help."""

    retryable: bool = True
    code: str = "provider_error"

    def __init__(self, message: str, *, usage: Usage | None = None) -> None:
        super().__init__(message)
        self.usage = usage or Usage()


class NotConfiguredError(ProviderError):
    retryable = False
    code = "not_configured"


class AuthError(ProviderError):
    retryable = False
    code = "auth"


class RateLimitedError(ProviderError):
    code = "rate_limited"


class UnavailableError(ProviderError):
    """Network trouble, timeouts, overload and 5xx."""

    code = "unavailable"


class BadRequestError(ProviderError):
    """The request itself was rejected (bad model id, too large); retrying won't help."""

    retryable = False
    code = "bad_request"


class BadOutputError(ProviderError):
    """The model answered but not usably: refusal, truncation, schema mismatch."""

    code = "bad_output"


class LLMProvider(Protocol):
    name: str
    is_local: bool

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
        """One structured call. ``system`` must be stable across calls (prompt cache).

        ``context`` (optional) is sent before ``user`` and marked for caching
        too: large data that repeats across calls, such as a whole transcript
        that several chat questions are asked about.
        """
        ...
