"""Deterministic in-memory LLM provider for automated tests."""

from __future__ import annotations

from backend.app.genie.llm import LlmRequest, LlmResult
from backend.app.genie.llm_errors import (
    GenieLlmError,
    GenieLlmOutputError,
    GenieLlmUnavailableError,
)
from backend.app.genie.llm_tools import LlmTurnRequest, LlmTurnResult, ToolProposal

_OUTPUT = "Gemini returned an unusable response"
_UNAVAILABLE = "Gemini provider is unavailable"

FakeTurn = str | tuple[ToolProposal, ...] | LlmTurnResult | Exception


class FakeLlmProvider:
    """Return queued replies without contacting Gemini."""

    def __init__(
        self,
        replies: list[str] | None = None,
        error: GenieLlmError | None = None,
        turns: list[FakeTurn] | None = None,
    ) -> None:
        self.replies = list(replies or ["Fake Genie reply"])
        self.error = error
        self.turns = list(turns or [])
        self.requests: list[LlmRequest] = []
        self.turn_requests: list[LlmTurnRequest] = []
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

    async def generate_turn(self, request: LlmTurnRequest) -> LlmTurnResult:
        if self.closed:
            raise GenieLlmUnavailableError(_UNAVAILABLE)
        self.turn_requests.append(request)
        if self.error is not None:
            raise self.error
        if self.turns:
            outcome = self.turns.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            if isinstance(outcome, LlmTurnResult):
                return outcome
            if isinstance(outcome, tuple):
                return LlmTurnResult(
                    kind="tool_calls",
                    model="fake-llm",
                    finish_reason="STOP",
                    proposals=outcome,
                )
            text = str(outcome).strip()
            if not text:
                raise GenieLlmOutputError(_OUTPUT)
            return LlmTurnResult(
                kind="text",
                text=text,
                model="fake-llm",
                finish_reason="STOP",
            )
        result = await self.generate(
            LlmRequest(
                messages=request.messages,
                system_instruction=request.system_instruction,
                model=request.model,
                timeout_seconds=request.timeout_seconds,
            )
        )
        return LlmTurnResult(
            kind="text",
            text=result.text,
            model=result.model,
            finish_reason=result.finish_reason,
        )

    async def aclose(self) -> None:
        self.closed = True
