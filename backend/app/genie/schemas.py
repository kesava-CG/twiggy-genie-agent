"""Typed request and response bodies for the Genie chat route."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ConversationState = Literal[
    "collecting",
    "awaiting_clarification",
    "awaiting_confirmation",
    "awaiting_reconfirmation",
    "ordered",
]
MessageRole = Literal["user", "assistant"]

CONVERSATION_ID_PATTERN = r"^[A-Za-z0-9_-]{16,128}$"


class GenieChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=4000)
    conversation_id: str | None = Field(default=None, pattern=CONVERSATION_ID_PATTERN)
    language_code: Literal["en-IN", "te-IN"] | None = None


class GenieMessageResponse(BaseModel):
    role: MessageRole
    content: str


class GenieChatResponse(BaseModel):
    conversation_id: str
    status: Literal["ok", "not_ready"]
    detail: str
    state: ConversationState
    messages: list[GenieMessageResponse]
