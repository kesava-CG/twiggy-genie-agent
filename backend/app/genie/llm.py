"""Gemini provider adapter for bounded Genie text generation."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Protocol, Self

import httpx
import httpx2
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from backend.app.config import get_settings, usable_gemini_api_key
from backend.app.genie.llm_context import (
    DEFAULT_SYSTEM_INSTRUCTION,
    LlmMessage,
    build_llm_messages,
)
from backend.app.genie.llm_errors import (
    GenieLlmAuthError,
    GenieLlmConfigError,
    GenieLlmError,
    GenieLlmOutputError,
    GenieLlmRateLimitError,
    GenieLlmRequestError,
    GenieLlmTimeoutError,
    GenieLlmUnavailableError,
)
from backend.app.genie.memory import Conversation
from backend.app.redact import redact

logger = logging.getLogger("twiggy")

MAX_LLM_ATTEMPTS = 2
_RETRY_BACKOFF_SECONDS = 0.1
_RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504, 529}
_TIMEOUT_TYPES = (
    TimeoutError,
    httpx.TimeoutException,
    httpx2.TimeoutException,
)
_TRANSPORT_TYPES = (
    httpx.HTTPError,
    httpx2.HTTPError,
    OSError,
)
_PROVIDER_FAILURES = (
    genai_errors.APIError,
    *_TIMEOUT_TYPES,
    *_TRANSPORT_TYPES,
    RuntimeError,
    TypeError,
    ValueError,
)
_AUTH_STATUS = {401, 403}
_BLOCKED_FINISH_REASONS = {
    "SAFETY",
    "RECITATION",
    "BLOCKLIST",
    "PROHIBITED_CONTENT",
    "SPII",
    "IMAGE_SAFETY",
    "IMAGE_PROHIBITED_CONTENT",
}
_CONFIG = "Gemini provider is not configured"
_AUTH = "Gemini authentication failed"
_TIMEOUT = "Gemini request timed out"
_RATE_LIMIT = "Gemini rate limit exceeded"
_UNAVAILABLE = "Gemini provider is unavailable"
_REQUEST = "Gemini request was rejected"
_OUTPUT = "Gemini returned an unusable response"


@dataclass(frozen=True)
class LlmRequest:
    """One bounded generation request."""

    messages: tuple[LlmMessage, ...]
    system_instruction: str = DEFAULT_SYSTEM_INSTRUCTION
    model: str | None = None
    timeout_seconds: float | None = None


@dataclass(frozen=True)
class LlmResult:
    """Validated model text and safe metadata."""

    text: str
    model: str
    finish_reason: str


class LlmProvider(Protocol):
    """Reusable async text-generation provider."""

    async def generate(self, request: LlmRequest) -> LlmResult:
        """Return validated model text for one bounded request."""

    async def aclose(self) -> None:
        """Release provider resources. Safe to call more than once."""


def request_from_conversation(
    conversation: Conversation,
    *,
    system_instruction: str = DEFAULT_SYSTEM_INSTRUCTION,
) -> LlmRequest:
    """Build a provider request from an owned conversation snapshot."""
    return LlmRequest(
        messages=build_llm_messages(conversation),
        system_instruction=system_instruction,
    )


class GeminiProvider:
    """Official Google Gen AI adapter with explicit credentials and cleanup."""

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str | None = None,
        timeout_seconds: float | None = None,
        max_output_chars: int | None = None,
        client_factory: Any | None = None,
    ) -> None:
        settings = get_settings()
        key = usable_gemini_api_key(api_key)
        if key is None:
            raise GenieLlmConfigError(_CONFIG)
        self._api_key = key
        self._model = (model or settings.gemini_model).strip()
        if not self._model:
            raise GenieLlmConfigError(_CONFIG)
        self._timeout_seconds = (
            timeout_seconds if timeout_seconds is not None else settings.genie_llm_timeout_seconds
        )
        self._max_output_chars = (
            max_output_chars
            if max_output_chars is not None
            else settings.genie_llm_max_output_chars
        )
        factory = client_factory or genai.Client
        self._client = factory(
            api_key=self._api_key,
            http_options=types.HttpOptions(
                timeout=max(1, int(self._timeout_seconds * 1000)),
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        self._closed = False

    @classmethod
    def from_settings(cls, **overrides: Any) -> GeminiProvider:
        settings = get_settings()
        return cls(
            api_key=settings.gemini_api_key,
            model=settings.gemini_model,
            timeout_seconds=settings.genie_llm_timeout_seconds,
            max_output_chars=settings.genie_llm_max_output_chars,
            **overrides,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        await self.aclose()

    async def generate(self, request: LlmRequest) -> LlmResult:
        if self._closed:
            raise GenieLlmUnavailableError(_UNAVAILABLE)
        timeout = (
            request.timeout_seconds
            if request.timeout_seconds is not None
            else self._timeout_seconds
        )
        model = request.model or self._model
        deadline = time.monotonic() + timeout
        last_error: GenieLlmError | None = None
        for attempt in range(1, MAX_LLM_ATTEMPTS + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise GenieLlmTimeoutError(_TIMEOUT)
            try:
                response = await asyncio.wait_for(
                    self._generate_once(request, model),
                    timeout=remaining,
                )
                return validate_model_response(
                    response,
                    model=model,
                    max_output_chars=self._max_output_chars,
                )
            except asyncio.CancelledError:
                raise
            except TimeoutError as exc:
                logger.error("Gemini request failed: %s", type(exc).__name__)
                raise GenieLlmTimeoutError(_TIMEOUT) from None
            except _PROVIDER_FAILURES as exc:
                last_error = _map_provider_error(exc)
                logger.error("Gemini request failed: %s", type(exc).__name__)
                if not _is_retryable(exc, last_error):
                    raise last_error from None
            if attempt >= MAX_LLM_ATTEMPTS:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise GenieLlmTimeoutError(_TIMEOUT)
            await asyncio.sleep(min(_RETRY_BACKOFF_SECONDS, remaining))
        if last_error is not None:
            raise last_error
        raise GenieLlmUnavailableError(_UNAVAILABLE)

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        client = self._client
        self._client = None
        self._api_key = ""
        if client is None:
            return
        aio = getattr(client, "aio", None)
        if aio is not None and hasattr(aio, "aclose"):
            await aio.aclose()
        close = getattr(client, "close", None)
        if callable(close):
            close()

    async def _generate_once(self, request: LlmRequest, model: str) -> Any:
        contents = [
            types.Content(
                role="user" if message.role == "user" else "model",
                parts=[types.Part.from_text(text=message.content)],
            )
            for message in request.messages
        ]
        config = types.GenerateContentConfig(
            system_instruction=request.system_instruction,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        return await self._client.aio.models.generate_content(
            model=model,
            contents=contents,
            config=config,
        )


def validate_model_response(
    response: Any,
    *,
    model: str,
    max_output_chars: int,
) -> LlmResult:
    """Accept only safe text from a successful Gemini candidate."""
    feedback = getattr(response, "prompt_feedback", None)
    if feedback is not None and getattr(feedback, "block_reason", None):
        raise GenieLlmOutputError(_OUTPUT)
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        raise GenieLlmOutputError(_OUTPUT)
    candidate = candidates[0]
    finish_reason = _finish_reason(candidate)
    if finish_reason in _BLOCKED_FINISH_REASONS:
        raise GenieLlmOutputError(_OUTPUT)
    if finish_reason != "STOP":
        raise GenieLlmOutputError(_OUTPUT)
    if _function_calls(response, candidate):
        raise GenieLlmOutputError(_OUTPUT)
    text = getattr(response, "text", None)
    if not isinstance(text, str):
        text = _candidate_text(candidate)
    cleaned = redact(text or "").strip()
    if not cleaned:
        raise GenieLlmOutputError(_OUTPUT)
    if len(cleaned) > max_output_chars:
        raise GenieLlmOutputError(_OUTPUT)
    return LlmResult(text=cleaned, model=model, finish_reason=finish_reason)


def _finish_reason(candidate: Any) -> str:
    reason = getattr(candidate, "finish_reason", None)
    if reason is None:
        return ""
    value = getattr(reason, "value", reason)
    return str(value).upper()


def _function_calls(response: Any, candidate: Any) -> bool:
    calls = getattr(response, "function_calls", None)
    if calls:
        return True
    content = getattr(candidate, "content", None)
    parts = getattr(content, "parts", None) or []
    return any(getattr(part, "function_call", None) is not None for part in parts)


def _candidate_text(candidate: Any) -> str:
    content = getattr(candidate, "content", None)
    parts = getattr(content, "parts", None) or []
    texts = [part.text for part in parts if getattr(part, "text", None)]
    return "".join(texts)


def _status_code(exc: BaseException) -> int | None:
    code = getattr(exc, "code", None)
    return code if isinstance(code, int) else None


def _map_provider_error(exc: BaseException) -> GenieLlmError:
    if isinstance(exc, GenieLlmError):
        return exc
    if isinstance(exc, _TIMEOUT_TYPES):
        return GenieLlmTimeoutError(_TIMEOUT)
    status = _status_code(exc)
    if status in _AUTH_STATUS:
        return GenieLlmAuthError(_AUTH)
    if status == 429:
        return GenieLlmRateLimitError(_RATE_LIMIT)
    if status in _RETRYABLE_STATUS or isinstance(
        exc, (genai_errors.ServerError, *_TRANSPORT_TYPES)
    ):
        return GenieLlmUnavailableError(_UNAVAILABLE)
    if isinstance(exc, genai_errors.ClientError) or (status is not None and 400 <= status < 500):
        return GenieLlmRequestError(_REQUEST)
    logger.error("Gemini provider failed: %s", redact(type(exc).__name__))
    return GenieLlmUnavailableError(_UNAVAILABLE)


def _is_retryable(exc: BaseException, mapped: GenieLlmError) -> bool:
    if isinstance(mapped, (GenieLlmAuthError, GenieLlmRequestError, GenieLlmOutputError)):
        return False
    if isinstance(mapped, GenieLlmTimeoutError):
        return False
    status = _status_code(exc)
    return status in _RETRYABLE_STATUS or isinstance(
        mapped, (GenieLlmRateLimitError, GenieLlmUnavailableError)
    )
