"""Typed Gemini tool-calling structures used by the orchestrator."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from backend.app.genie.llm_context import DEFAULT_SYSTEM_INSTRUCTION, LlmMessage

MAX_PROPOSALS_PER_TURN = 3
# Model generate_turn calls allowed while handling one user message.
# This is not a conversation-length limit. Later user messages start a new loop.
MAX_MODEL_TURNS = 4
MAX_MCP_CALLS = 6

TurnKind = Literal["text", "tool_calls"]


@dataclass(frozen=True)
class ToolDeclaration:
    """One allowlisted function declaration sent to Gemini."""

    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class ToolProposal:
    """One model-proposed tool call after structural parsing."""

    name: str
    arguments: dict[str, Any]
    call_id: str | None = None


@dataclass(frozen=True)
class ToolFunctionResponse:
    """One sanitized function response matched to an original call."""

    name: str
    response: dict[str, Any]
    call_id: str | None = None


@dataclass(frozen=True)
class LlmTurnRequest:
    """One orchestration turn. Replay contents stay inside the provider boundary."""

    messages: tuple[LlmMessage, ...]
    tools: tuple[ToolDeclaration, ...] = ()
    system_instruction: str = DEFAULT_SYSTEM_INSTRUCTION
    replay_contents: tuple[Any, ...] = ()
    function_responses: tuple[ToolFunctionResponse, ...] = ()
    model: str | None = None
    timeout_seconds: float | None = None


@dataclass(frozen=True)
class LlmTurnResult:
    """Validated model text or tool-call proposals. Replay data is internal."""

    kind: TurnKind
    model: str
    finish_reason: str
    text: str = ""
    proposals: tuple[ToolProposal, ...] = ()
    replay_content: Any = field(default=None, repr=False, compare=False)
    input_tokens: int | None = None
    output_tokens: int | None = None
