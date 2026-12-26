"""Sanitized evaluation error classes. Messages never include secrets."""

from __future__ import annotations

from typing import Any

import httpx

from backend.app.redact import redact

PROVIDER_FAILURES = frozenset(
    {
        "gemini_timeout",
        "gemini_rate_limit",
        "gemini_provider_unavailable",
    }
)
AGENT_FAILURES = frozenset({"agent_execution_failure"})
APPLICATION_FAILURES = frozenset({"application_timeout"})
AUTHENTICATION_FAILURES = frozenset({"authentication_failure"})
KNOWN_CLASSES = (
    PROVIDER_FAILURES
    | AGENT_FAILURES
    | APPLICATION_FAILURES
    | AUTHENTICATION_FAILURES
)


def classify_chat_error(status_code: int, payload: Any) -> str:
    """Return a sanitized evaluation error class for a failed chat response."""
    code = payload.get("code") if isinstance(payload, dict) else None
    if isinstance(code, str) and code in KNOWN_CLASSES:
        return code
    if status_code == 401:
        return "authentication_failure"
    if status_code == 504:
        return "application_timeout"
    if status_code == 429:
        return "gemini_rate_limit"
    if status_code == 503:
        return "gemini_provider_unavailable"
    if status_code >= 500:
        return "agent_execution_failure"
    return "agent_execution_failure"


def classify_exception(exc: BaseException) -> str:
    """Classify an evaluation exception without exposing its raw message."""
    name = type(exc).__name__
    if name in {"GenieLlmTimeoutError", "TimeoutError"}:
        return "gemini_timeout"
    if name == "GenieLlmRateLimitError":
        return "gemini_rate_limit"
    if name in {"GenieLlmUnavailableError", "GenieLlmConfigError"}:
        return "gemini_provider_unavailable"
    if name in {"GenieLlmAuthError", "GenieMcpAuthError"}:
        return "authentication_failure"
    if isinstance(exc, httpx.TimeoutException) or name == "GenieMcpTimeoutError":
        return "application_timeout"
    if name in {"GenieLlmError", "GenieMcpError", "GenieMcpConnectionError", "GenieMcpProtocolError"}:
        return "agent_execution_failure"
    return "agent_execution_failure"


def failure_kind(error_class: str | None, *, task_success: bool, error: str | None) -> str | None:
    """Separate provider, agent, application and authentication failures."""
    if error_class in PROVIDER_FAILURES:
        return "provider"
    if error_class in AGENT_FAILURES:
        return "agent"
    if error_class in APPLICATION_FAILURES:
        return "application"
    if error_class in AUTHENTICATION_FAILURES:
        return "authentication"
    if error:
        if error.startswith("chat_http_"):
            return "unclassified"
        return "agent"
    if not task_success:
        return "agent"
    return None


def sanitized_error(error_class: str, detail: str | None = None) -> str:
    """Return a short error label that cannot include credentials."""
    cleaned = redact(detail).strip() if detail else ""
    if cleaned:
        return f"{error_class}:{cleaned[:120]}"
    return error_class
