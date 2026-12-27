"""Sarvam AI provider adapter for bounded Genie text and tool-call generation."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from dataclasses import replace
from typing import Any, NoReturn, Self

import httpx
from sarvamai import AsyncSarvamAI
from sarvamai.core.api_error import ApiError

from backend.app.config import get_settings, usable_sarvam_api_key
from backend.app.genie.llm import LlmRequest, LlmResult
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
from backend.app.redact import redact

logger = logging.getLogger("twiggy")

MAX_LLM_ATTEMPTS = 3
_MAX_TOKENS = 4096
_RETRY_BACKOFF_BASE_SECONDS = 1.0
_RETRY_BACKOFF_MAX_SECONDS = 8.0
_RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
_AUTH_STATUS = {401, 403}
_TIMEOUT_TYPES = (TimeoutError, httpx.TimeoutException)
_TRANSPORT_TYPES = (httpx.HTTPError, OSError)
_CONFIG = "Sarvam provider is not configured"
_AUTH = "Sarvam authentication failed"
_TIMEOUT = "Sarvam request timed out"
_RATE_LIMIT = "Sarvam rate limit exceeded"
_UNAVAILABLE = "Sarvam provider is unavailable"
_REQUEST = "Sarvam request was rejected"
_OUTPUT = "Sarvam returned an unusable response"
_REQUEST_OPTIONS = {"max_retries": 0}


class SarvamProvider:
    """Official Sarvam V2 chat-completions adapter. Tool execution stays on the server."""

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
        key = usable_sarvam_api_key(api_key)
        if key is None:
            raise GenieLlmConfigError(_CONFIG)
        self._api_key = key
        self._model = (model or settings.sarvam_model).strip()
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
        factory = client_factory or AsyncSarvamAI
        self._client = factory(
            api_subscription_key=self._api_key,
            timeout=self._timeout_seconds,
            logging={"silent": True},
        )
        self._closed = False

    @classmethod
    def from_settings(cls, **overrides: Any) -> SarvamProvider:
        settings = get_settings()
        return cls(
            api_key=settings.sarvam_api_key,
            model=settings.sarvam_model,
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
            call=lambda: self._complete(request.messages, request.system_instruction, model, tools=()),
        )
        return validate_sarvam_response(
            response,
            model=model,
            max_output_chars=self._max_output_chars,
        )

    async def generate_turn(self, request: LlmTurnRequest) -> LlmTurnResult:
        model = request.model or self._model
        response = await self._invoke(
            timeout_seconds=request.timeout_seconds,
            call=lambda: self._complete_turn(request, model),
        )
        result = validate_sarvam_turn(
            response,
            model=model,
            max_output_chars=self._max_output_chars,
        )
        input_tokens, output_tokens = read_sarvam_usage(response)
        return replace(result, input_tokens=input_tokens, output_tokens=output_tokens)

    async def _complete(
        self,
        messages: tuple[Any, ...],
        system_instruction: str,
        model: str,
        *,
        tools: tuple[Any, ...],
    ) -> Any:
        payload: dict[str, Any] = {
            "messages": _chat_messages(messages, system_instruction),
            "model": model,
            "max_tokens": _MAX_TOKENS,
            "reasoning_effort": "medium",
            "stream": False,
            "request_options": dict(_REQUEST_OPTIONS),
        }
        if tools:
            payload["tools"] = [_tool_payload(tool) for tool in tools]
            payload["tool_choice"] = "auto"
            payload["parallel_tool_calls"] = True
        return await self._client.chat.completions_v2(**payload)

    async def _complete_turn(self, request: LlmTurnRequest, model: str) -> Any:
        messages = _turn_messages(request)
        payload: dict[str, Any] = {
            "messages": messages,
            "model": model,
            "max_tokens": _MAX_TOKENS,
            "reasoning_effort": "medium",
            "stream": False,
            "request_options": dict(_REQUEST_OPTIONS),
        }
        if request.tools:
            payload["tools"] = [_tool_payload(tool) for tool in request.tools]
            payload["tool_choice"] = "auto"
            payload["parallel_tool_calls"] = True
        return await self._client.chat.completions_v2(**payload)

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
                logger.error("Sarvam request failed: %s", type(exc).__name__)
                raise GenieLlmTimeoutError(_TIMEOUT) from None
            except (ApiError, *_TIMEOUT_TYPES, *_TRANSPORT_TYPES, RuntimeError, TypeError, ValueError) as exc:
                last_failure = exc
                last_error = _map_provider_error(exc)
                logger.error("Sarvam request failed: %s", _provider_failure_summary(exc))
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
        closer = getattr(client, "aclose", None)
        if callable(closer):
            result = closer()
            if asyncio.iscoroutine(result):
                await result
            return
        wrapper = getattr(client, "_client_wrapper", None)
        http = getattr(wrapper, "httpx_client", None)
        inner = getattr(http, "httpx_client", None)
        aclose = getattr(inner, "aclose", None)
        if callable(aclose):
            await aclose()


def validate_sarvam_response(response: Any, *, model: str, max_output_chars: int) -> LlmResult:
    """Accept only safe text from a successful Sarvam completion."""
    choice = _first_choice(response)
    finish_reason = _finish_reason(choice)
    message = getattr(choice, "message", None)
    if finish_reason == "content_filter":
        raise GenieLlmOutputError(_OUTPUT)
    if _tool_calls(message):
        raise GenieLlmOutputError(_OUTPUT)
    if finish_reason != "stop":
        raise GenieLlmOutputError(_OUTPUT)
    text = _message_text(message)
    cleaned = redact(text).strip()
    if not cleaned or len(cleaned) > max_output_chars:
        raise GenieLlmOutputError(_OUTPUT)
    return LlmResult(text=cleaned, model=model, finish_reason=finish_reason)


def validate_sarvam_turn(response: Any, *, model: str, max_output_chars: int) -> LlmTurnResult:
    """Accept either a final text reply or typed tool-call proposals."""
    choice = _first_choice(response)
    finish_reason = _finish_reason(choice)
    message = getattr(choice, "message", None)
    if finish_reason == "content_filter":
        _reject_turn("content_filter")
    if message is None:
        _reject_turn("missing_message")
    proposals = _parse_proposals(message)
    if proposals:
        if len(proposals) > MAX_PROPOSALS_PER_TURN:
            _reject_turn(f"excessive_tool_calls count={len(proposals)}")
        return LlmTurnResult(
            kind="tool_calls",
            model=model,
            finish_reason=finish_reason or "tool_calls",
            proposals=proposals,
            replay_content=_assistant_replay(message, proposals),
        )
    if not finish_reason:
        _reject_turn("missing_finish_reason")
    if finish_reason != "stop":
        _reject_turn(f"invalid_finish_reason reason={_safe_reason(finish_reason)}")
    cleaned = redact(_message_text(message)).strip()
    if not cleaned:
        _reject_turn("empty_content")
    if len(cleaned) > max_output_chars:
        _reject_turn("content_too_long")
    return LlmTurnResult(
        kind="text",
        text=cleaned,
        model=model,
        finish_reason=finish_reason,
        replay_content={"role": "assistant", "content": cleaned},
    )


def _reject_turn(reason: str) -> NoReturn:
    """Log why a Sarvam turn was rejected. The provider body is never logged."""
    logger.info("Sarvam turn rejected: %s", reason)
    raise GenieLlmOutputError(_OUTPUT)


def _safe_reason(reason: str) -> str:
    cleaned = "".join(char for char in reason if char.isalnum() or char in {"_", "-"})
    return cleaned[:32] or "unknown"


def read_sarvam_usage(response: Any) -> tuple[int | None, int | None]:
    """Return Sarvam prompt and completion token counts when present."""
    usage = getattr(response, "usage", None)
    if usage is None:
        return None, None
    return _token_count(getattr(usage, "prompt_tokens", None)), _token_count(
        getattr(usage, "completion_tokens", None)
    )


def _chat_messages(messages: tuple[Any, ...], system_instruction: str) -> list[dict[str, Any]]:
    payload = [{"role": "system", "content": system_instruction}]
    for message in messages:
        role = "assistant" if getattr(message, "role", "") == "assistant" else "user"
        content = getattr(message, "content", "")
        if not isinstance(content, str):
            raise GenieLlmOutputError(_OUTPUT)
        payload.append({"role": role, "content": content})
    return payload


def _turn_messages(request: LlmTurnRequest) -> list[dict[str, Any]]:
    messages = [{"role": "system", "content": request.system_instruction}]
    if request.replay_contents:
        for item in request.replay_contents:
            messages.extend(_messages_from_replay(item))
    else:
        messages.extend(_chat_messages(request.messages, "")[1:])
    for item in request.function_responses:
        messages.append(_tool_result_message(item.name, item.call_id, item.response))
    return messages


def _messages_from_replay(item: Any) -> list[dict[str, Any]]:
    if isinstance(item, dict):
        role = item.get("role")
        if role == "tool_results":
            results = item.get("results")
            if not isinstance(results, list):
                raise GenieLlmOutputError(_OUTPUT)
            converted = []
            for entry in results:
                if not isinstance(entry, dict):
                    raise GenieLlmOutputError(_OUTPUT)
                converted.append(
                    _tool_result_message(
                        entry.get("name"),
                        entry.get("call_id"),
                        entry.get("response"),
                    )
                )
            return converted
        if role in {"system", "user", "assistant", "tool"}:
            return [_normalize_message(item)]
        raise GenieLlmOutputError(_OUTPUT)
    return _messages_from_gemini_content(item)


def _messages_from_gemini_content(item: Any) -> list[dict[str, Any]]:
    role = getattr(item, "role", None)
    parts = getattr(item, "parts", None)
    if role not in {"user", "model", "assistant"} or not isinstance(parts, (list, tuple)):
        raise GenieLlmOutputError(_OUTPUT)
    texts: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    tool_results: list[dict[str, Any]] = []
    for part in parts:
        text = getattr(part, "text", None)
        if isinstance(text, str) and text:
            texts.append(text)
        function_call = getattr(part, "function_call", None)
        if function_call is not None:
            tool_calls.append(_tool_call_from_gemini(function_call))
        function_response = getattr(part, "function_response", None)
        if function_response is not None:
            tool_results.append(
                _tool_result_message(
                    getattr(function_response, "name", None),
                    getattr(function_response, "id", None),
                    getattr(function_response, "response", None),
                )
            )
    messages: list[dict[str, Any]] = []
    if tool_calls:
        assistant: dict[str, Any] = {
            "role": "assistant",
            "content": "".join(texts) or None,
            "tool_calls": tool_calls,
        }
        messages.append(assistant)
    elif texts or role == "user":
        messages.append(
            {
                "role": "user" if role == "user" else "assistant",
                "content": "".join(texts),
            }
        )
    messages.extend(tool_results)
    if not messages:
        raise GenieLlmOutputError(_OUTPUT)
    return messages


def _normalize_message(item: dict[str, Any]) -> dict[str, Any]:
    role = item.get("role")
    message: dict[str, Any] = {"role": role}
    content = item.get("content")
    if content is not None and not isinstance(content, str):
        raise GenieLlmOutputError(_OUTPUT)
    if role == "tool":
        call_id = item.get("tool_call_id")
        if not isinstance(content, str) or not isinstance(call_id, str) or not call_id:
            raise GenieLlmOutputError(_OUTPUT)
        message["content"] = content
        message["tool_call_id"] = call_id
        return message
    message["content"] = content if isinstance(content, str) else ""
    tool_calls = item.get("tool_calls")
    if tool_calls is not None:
        if not isinstance(tool_calls, list):
            raise GenieLlmOutputError(_OUTPUT)
        message["tool_calls"] = tool_calls
        if content is None:
            message["content"] = None
    reasoning = item.get("reasoning_content")
    if isinstance(reasoning, str) and reasoning:
        message["reasoning_content"] = reasoning
    return message


def _tool_payload(tool: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.parameters,
        },
    }


def _tool_result_message(name: object, call_id: object, response: object) -> dict[str, Any]:
    if not isinstance(name, str) or not name.strip():
        raise GenieLlmOutputError(_OUTPUT)
    if not isinstance(call_id, str) or not call_id:
        raise GenieLlmOutputError(_OUTPUT)
    if not isinstance(response, dict):
        raise GenieLlmOutputError(_OUTPUT)
    return {
        "role": "tool",
        "tool_call_id": call_id,
        "content": json.dumps(
            {"name": name, "untrusted_tool_result": True, "data": response},
            ensure_ascii=True,
            default=str,
        ),
    }


def _tool_call_from_gemini(function_call: Any) -> dict[str, Any]:
    name = getattr(function_call, "name", None)
    call_id = getattr(function_call, "id", None)
    args = getattr(function_call, "args", None) or {}
    if not isinstance(name, str) or not name or not isinstance(call_id, str) or not call_id:
        raise GenieLlmOutputError(_OUTPUT)
    if not isinstance(args, dict):
        raise GenieLlmOutputError(_OUTPUT)
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=True)},
    }


def _parse_proposals(message: Any) -> tuple[ToolProposal, ...]:
    raw_calls = list(_tool_calls(message))
    proposals: list[ToolProposal] = []
    seen: set[str] = set()
    for call in raw_calls:
        call_id = getattr(call, "id", None)
        function = getattr(call, "function", None)
        name = getattr(function, "name", None) if function is not None else None
        if not isinstance(call_id, str) or not call_id or call_id in seen:
            _reject_turn("malformed_tool_proposal")
        if not isinstance(name, str) or not name.strip():
            _reject_turn("malformed_tool_proposal")
        seen.add(call_id)
        proposals.append(
            ToolProposal(
                name=name.strip(),
                arguments=_parse_arguments(getattr(function, "arguments", None)),
                call_id=call_id,
            )
        )
    return tuple(proposals)


def _parse_arguments(raw: object) -> dict[str, Any]:
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    if not isinstance(raw, str):
        _reject_turn("invalid_argument_structure")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        _reject_turn("invalid_argument_structure")
    if not isinstance(parsed, dict):
        _reject_turn("invalid_argument_structure")
    return parsed


def _assistant_replay(message: Any, proposals: tuple[ToolProposal, ...]) -> dict[str, Any]:
    raw_calls = list(_tool_calls(message))
    tool_calls = []
    for call, proposal in zip(raw_calls, proposals, strict=True):
        function = getattr(call, "function", None)
        arguments = getattr(function, "arguments", None)
        if isinstance(arguments, dict):
            arguments = json.dumps(arguments, ensure_ascii=True)
        if not isinstance(arguments, str):
            arguments = json.dumps(proposal.arguments, ensure_ascii=True)
        tool_calls.append(
            {
                "id": proposal.call_id,
                "type": "function",
                "function": {"name": proposal.name, "arguments": arguments},
            }
        )
    content = getattr(message, "content", None)
    replay: dict[str, Any] = {
        "role": "assistant",
        "content": content if isinstance(content, str) else None,
        "tool_calls": tool_calls,
    }
    reasoning = getattr(message, "reasoning_content", None)
    if isinstance(reasoning, str) and reasoning:
        replay["reasoning_content"] = reasoning
    return replay


def _first_choice(response: Any) -> Any:
    choices = getattr(response, "choices", None) or []
    if not choices:
        _reject_turn("missing_choice")
    return choices[0]


def _finish_reason(choice: Any) -> str:
    reason = getattr(choice, "finish_reason", None)
    if reason is None:
        return ""
    value = getattr(reason, "value", reason)
    return str(value).lower()


def _tool_calls(message: Any) -> list[Any]:
    if message is None:
        return []
    calls = getattr(message, "tool_calls", None) or []
    return list(calls)


def _message_text(message: Any) -> str:
    if message is None:
        return ""
    content = getattr(message, "content", None)
    return content if isinstance(content, str) else ""


def _status_code(exc: BaseException) -> int | None:
    code = getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code
    code = getattr(exc, "code", None)
    return code if isinstance(code, int) else None


def _provider_failure_summary(exc: BaseException) -> str:
    parts = [type(exc).__name__]
    status = _status_code(exc)
    if status is not None:
        parts.append(f"status={status}")
    retry_after = _retry_after_seconds(exc)
    if retry_after is not None:
        parts.append(f"retry_after={retry_after}")
    return redact(" ".join(parts))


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
    if status in _RETRYABLE_STATUS or isinstance(exc, _TRANSPORT_TYPES):
        return GenieLlmUnavailableError(_UNAVAILABLE)
    if status is not None and 400 <= status < 500:
        return GenieLlmRequestError(_REQUEST)
    logger.error("Sarvam provider failed: %s", redact(type(exc).__name__))
    return GenieLlmUnavailableError(_UNAVAILABLE)


def _is_retryable(exc: BaseException, mapped: GenieLlmError) -> bool:
    if isinstance(
        mapped,
        (GenieLlmAuthError, GenieLlmRequestError, GenieLlmOutputError, GenieLlmTimeoutError),
    ):
        return False
    status = _status_code(exc)
    return status in _RETRYABLE_STATUS or isinstance(
        mapped, (GenieLlmRateLimitError, GenieLlmUnavailableError)
    )


def _retry_after_seconds(exc: BaseException | None) -> float | None:
    headers = getattr(exc, "headers", None)
    if not isinstance(headers, dict):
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
    retry_after = _retry_after_seconds(exc)
    if retry_after is not None:
        return min(retry_after, _RETRY_BACKOFF_MAX_SECONDS)
    ceiling = min(
        _RETRY_BACKOFF_MAX_SECONDS,
        _RETRY_BACKOFF_BASE_SECONDS * (2 ** (failed_attempt - 1)),
    )
    return random.uniform(0, ceiling)


def _token_count(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value
