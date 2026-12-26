"""Gemini provider adapter for bounded Genie text generation."""

from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass, replace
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
from backend.app.genie.llm_tools import (
    MAX_PROPOSALS_PER_TURN,
    LlmTurnRequest,
    LlmTurnResult,
    ToolProposal,
)
from backend.app.genie.memory import Conversation
from backend.app.redact import redact

logger = logging.getLogger("twiggy")

MAX_LLM_ATTEMPTS = 3
_RETRY_BACKOFF_BASE_SECONDS = 1.0
_RETRY_BACKOFF_MAX_SECONDS = 8.0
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

    async def generate_turn(self, request: LlmTurnRequest) -> LlmTurnResult:
        """Return validated text or typed tool-call proposals."""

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
        model = request.model or self._model
        response = await self._invoke(
            timeout_seconds=request.timeout_seconds,
            call=lambda: self._generate_once(request, model),
        )
        return validate_model_response(
            response,
            model=model,
            max_output_chars=self._max_output_chars,
        )

    async def generate_turn(self, request: LlmTurnRequest) -> LlmTurnResult:
        model = request.model or self._model
        response = await self._invoke(
            timeout_seconds=request.timeout_seconds,
            call=lambda: self._generate_turn_once(request, model),
        )
        result = validate_model_turn(
            response,
            model=model,
            max_output_chars=self._max_output_chars,
        )
        input_tokens, output_tokens = read_usage_tokens(response)
        return replace(result, input_tokens=input_tokens, output_tokens=output_tokens)

    async def _invoke(self, *, timeout_seconds: float | None, call: Any) -> Any:
        if self._closed:
            raise GenieLlmUnavailableError(_UNAVAILABLE)
        timeout = timeout_seconds if timeout_seconds is not None else self._timeout_seconds
        deadline = time.monotonic() + timeout
        last_error: GenieLlmError | None = None
        last_failure: BaseException | None = None
        for attempt in range(1, MAX_LLM_ATTEMPTS + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise GenieLlmTimeoutError(_TIMEOUT)
            try:
                return await asyncio.wait_for(call(), timeout=remaining)
            except asyncio.CancelledError:
                raise
            except TimeoutError as exc:
                logger.error("Gemini request failed: %s", type(exc).__name__)
                raise GenieLlmTimeoutError(_TIMEOUT) from None
            except _PROVIDER_FAILURES as exc:
                last_failure = exc
                last_error = _map_provider_error(exc)
                logger.error("Gemini request failed: %s", _provider_failure_summary(exc))
                if not _is_retryable(exc, last_error):
                    raise last_error from None
            if attempt >= MAX_LLM_ATTEMPTS:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise GenieLlmTimeoutError(_TIMEOUT)
            await asyncio.sleep(min(_retry_delay_seconds(attempt, last_failure), remaining))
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

    async def _generate_turn_once(self, request: LlmTurnRequest, model: str) -> Any:
        contents = turn_contents(request)
        declarations = [
            types.FunctionDeclaration(
                name=tool.name,
                description=tool.description,
                parameters_json_schema=tool.parameters,
            )
            for tool in request.tools
        ]
        config = types.GenerateContentConfig(
            system_instruction=request.system_instruction,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            tools=[types.Tool(function_declarations=declarations)] if declarations else None,
            tool_config=types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(mode="AUTO")
            )
            if declarations
            else None,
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


def validate_model_turn(
    response: Any,
    *,
    model: str,
    max_output_chars: int,
) -> LlmTurnResult:
    """Accept either a final text reply or typed tool-call proposals."""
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
    content = getattr(candidate, "content", None)
    proposals = _parse_proposals(response, candidate)
    if proposals:
        if len(proposals) > MAX_PROPOSALS_PER_TURN:
            raise GenieLlmOutputError(_OUTPUT)
        return LlmTurnResult(
            kind="tool_calls",
            model=model,
            finish_reason=finish_reason or "STOP",
            proposals=proposals,
            replay_content=content,
        )
    if finish_reason != "STOP":
        raise GenieLlmOutputError(_OUTPUT)
    text = getattr(response, "text", None)
    if not isinstance(text, str):
        text = _candidate_text(candidate)
    cleaned = redact(text or "").strip()
    if not cleaned:
        raise GenieLlmOutputError(_OUTPUT)
    if len(cleaned) > max_output_chars:
        raise GenieLlmOutputError(_OUTPUT)
    return LlmTurnResult(
        kind="text",
        text=cleaned,
        model=model,
        finish_reason=finish_reason,
        replay_content=content,
    )


def turn_contents(request: LlmTurnRequest) -> list[Any]:
    """Build Gemini contents from messages, provider replay, and tool results."""
    if request.replay_contents:
        contents: list[Any] = []
        for item in request.replay_contents:
            contents.extend(_gemini_contents_from_replay(item))
    else:
        contents = [
            types.Content(
                role="user" if message.role == "user" else "model",
                parts=[types.Part.from_text(text=message.content)],
            )
            for message in request.messages
        ]
    if request.function_responses:
        contents.append(_gemini_function_responses(request.function_responses))
    return contents


def _gemini_contents_from_replay(item: Any) -> list[Any]:
    if isinstance(item, types.Content):
        return [item]
    if not isinstance(item, dict):
        raise GenieLlmOutputError(_OUTPUT)
    role = item.get("role")
    if role == "tool_results":
        results = item.get("results")
        if not isinstance(results, list):
            raise GenieLlmOutputError(_OUTPUT)
        responses = []
        for entry in results:
            if not isinstance(entry, dict):
                raise GenieLlmOutputError(_OUTPUT)
            name = entry.get("name")
            response = entry.get("response")
            call_id = entry.get("call_id")
            if not isinstance(name, str) or not name or not isinstance(response, dict):
                raise GenieLlmOutputError(_OUTPUT)
            responses.append(
                types.Part.from_function_response(
                    name=name,
                    response=response,
                    id=call_id if isinstance(call_id, str) and call_id else None,
                )
            )
        return [types.Content(role="user", parts=responses)] if responses else []
    if role in {"user", "assistant", "model"}:
        text = item.get("content")
        if text is None:
            text = ""
        if not isinstance(text, str):
            raise GenieLlmOutputError(_OUTPUT)
        gemini_role = "user" if role == "user" else "model"
        return [
            types.Content(
                role=gemini_role,
                parts=[types.Part.from_text(text=text)],
            )
        ]
    raise GenieLlmOutputError(_OUTPUT)


def _gemini_function_responses(responses: tuple[Any, ...]) -> Any:
    return types.Content(
        role="user",
        parts=[
            types.Part.from_function_response(
                name=item.name,
                response=item.response,
                id=item.call_id,
            )
            for item in responses
        ],
    )


def _parse_proposals(response: Any, candidate: Any) -> tuple[ToolProposal, ...]:
    raw_calls = list(getattr(response, "function_calls", None) or [])
    if not raw_calls:
        content = getattr(candidate, "content", None)
        parts = getattr(content, "parts", None) or []
        raw_calls = [
            part.function_call
            for part in parts
            if getattr(part, "function_call", None) is not None
        ]
    proposals: list[ToolProposal] = []
    for call in raw_calls:
        name = getattr(call, "name", None)
        if not isinstance(name, str) or not name.strip():
            raise GenieLlmOutputError(_OUTPUT)
        args = getattr(call, "args", None)
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise GenieLlmOutputError(_OUTPUT)
        call_id = getattr(call, "id", None)
        proposals.append(
            ToolProposal(
                name=name.strip(),
                arguments=dict(args),
                call_id=call_id if isinstance(call_id, str) and call_id else None,
            )
        )
    return tuple(proposals)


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


def _provider_failure_summary(exc: BaseException) -> str:
    """Return a redacted provider failure summary without credentials."""
    parts = [type(exc).__name__]
    status = _status_code(exc)
    if status is not None:
        parts.append(f"status={status}")
    provider_status = getattr(exc, "status", None)
    if isinstance(provider_status, str) and provider_status:
        parts.append(f"provider_status={provider_status}")
    details = getattr(exc, "details", None)
    quota_id = _quota_id(details)
    if quota_id:
        parts.append(f"quota_id={quota_id}")
    retry_after = _retry_after_seconds(exc)
    if retry_after is not None:
        parts.append(f"retry_after={retry_after}")
    retry_delay = _retry_delay_from_details(details)
    if retry_delay:
        parts.append(f"retry_delay={retry_delay}")
    return redact(" ".join(parts))


def _quota_id(details: object) -> str | None:
    error = details.get("error") if isinstance(details, dict) else None
    entries = error.get("details") if isinstance(error, dict) else None
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        violations = entry.get("violations")
        if not isinstance(violations, list):
            continue
        for violation in violations:
            if isinstance(violation, dict) and isinstance(violation.get("quotaId"), str):
                return violation["quotaId"]
    return None


def _retry_delay_from_details(details: object) -> str | None:
    error = details.get("error") if isinstance(details, dict) else None
    entries = error.get("details") if isinstance(error, dict) else None
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if isinstance(entry, dict) and isinstance(entry.get("retryDelay"), str):
            return entry["retryDelay"]
    return None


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


def _retry_after_seconds(exc: BaseException | None) -> float | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    raw = headers.get("Retry-After")
    if raw is None:
        raw = headers.get("retry-after")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if value < 0:
        return None
    return value


def _retry_delay_seconds(failed_attempt: int, exc: BaseException | None = None) -> float:
    """Return a bounded exponential delay with full jitter."""
    retry_after = _retry_after_seconds(exc)
    if retry_after is not None:
        return min(retry_after, _RETRY_BACKOFF_MAX_SECONDS)
    ceiling = min(
        _RETRY_BACKOFF_MAX_SECONDS,
        _RETRY_BACKOFF_BASE_SECONDS * (2 ** (failed_attempt - 1)),
    )
    return random.uniform(0, ceiling)


def read_usage_tokens(response: Any) -> tuple[int | None, int | None]:
    """Return provider input and output token counts when the response includes them."""
    metadata = getattr(response, "usage_metadata", None)
    if metadata is None:
        return None, None
    prompt = getattr(metadata, "prompt_token_count", None)
    tool_prompt = getattr(metadata, "tool_use_prompt_token_count", None)
    output = getattr(metadata, "candidates_token_count", None)
    input_tokens = _token_count(prompt)
    extra = _token_count(tool_prompt)
    if input_tokens is not None and extra is not None:
        input_tokens += extra
    elif input_tokens is None:
        input_tokens = extra
    return input_tokens, _token_count(output)


def _token_count(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value
