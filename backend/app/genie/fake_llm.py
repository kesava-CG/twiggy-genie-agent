"""Deterministic in-memory LLM provider for automated tests."""

from __future__ import annotations

from backend.app.genie.llm import LlmRequest, LlmResult
from backend.app.genie.llm_errors import (
    GenieLlmError,
    GenieLlmOutputError,
    GenieLlmUnavailableError,
)

_OUTPUT = "Gemini returned an unusable response"
_UNAVAILABLE = "Gemini provider is unavailable"


class FakeLlmProvider:
    """Return queued replies without contacting Gemini."""

    def __init__(
        self,
        replies: list[str] | None = None,
        error: GenieLlmError | None = None,
    ) -> None:
        self.replies = list(replies or ["Fake Genie reply"])
        self.error = error
        self.requests: list[LlmRequest] = []
        self.closed = False

    async def generate(self, request: LlmRequest) -> LlmResult:
        if self.closed:
            raise GenieLlmUnavailableError(_UNAVAILABLE)
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        if not self.replies:
            raise GenieLlmOutputError(_OUTPUT)
        text = self.replies.pop(0).strip()
        if not text:
            raise GenieLlmOutputError(_OUTPUT)
        return LlmResult(text=text, model="fake-llm", finish_reason="STOP")

    async def aclose(self) -> None:
        self.closed = True
