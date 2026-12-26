"""Authenticated Genie chat route."""

import re

from fastapi import APIRouter, Depends, Header, Request

from backend.app.deps import get_current_user
from backend.app.errors import CommerceError
from backend.app.genie.idempotency import IDEMPOTENCY_KEY_PATTERN, IdempotencyStore
from backend.app.genie.memory import ConversationStore
from backend.app.genie.orchestrator import GenieOrchestrator
from backend.app.genie.schemas import CONVERSATION_ID_PATTERN, GenieChatRequest, GenieChatResponse
from backend.app.genie.service import handle_chat, read_conversation
from backend.app.models import User

router = APIRouter()
_IDEMPOTENCY_KEY = re.compile(IDEMPOTENCY_KEY_PATTERN)
_CONVERSATION_ID = re.compile(CONVERSATION_ID_PATTERN)


def get_conversation_store(request: Request) -> ConversationStore:
    return request.app.state.genie_store


def get_idempotency_store(request: Request) -> IdempotencyStore:
    return request.app.state.genie_idempotency


def get_orchestrator(request: Request) -> GenieOrchestrator | None:
    llm = getattr(request.app.state, "genie_llm", None)
    journal = getattr(request.app.state, "genie_tool_journal", None)
    if llm is None or journal is None:
        return None
    factory = getattr(request.app.state, "genie_mcp_factory", None)
    return GenieOrchestrator(
        llm,
        journal,
        app=request.app,
        mcp_factory=factory,
    )


@router.post("/api/genie/chat", response_model=GenieChatResponse)
async def genie_chat(
    body: GenieChatRequest,
    request: Request,
    user: User = Depends(get_current_user),
    store: ConversationStore = Depends(get_conversation_store),
    idempotency: IdempotencyStore = Depends(get_idempotency_store),
    orchestrator: GenieOrchestrator | None = Depends(get_orchestrator),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> GenieChatResponse:
    if idempotency_key is None or not _IDEMPOTENCY_KEY.fullmatch(idempotency_key):
        raise CommerceError(422, "Idempotency-Key is required")
    header = request.headers.get("authorization") or ""
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise CommerceError(401, "Authentication required")
    return await handle_chat(
        store,
        idempotency,
        user.id,
        body,
        idempotency_key,
        token=token.strip(),
        orchestrator=orchestrator,
    )


@router.get("/api/genie/conversations/{conversation_id}", response_model=GenieChatResponse)
def genie_conversation(
    conversation_id: str,
    user: User = Depends(get_current_user),
    store: ConversationStore = Depends(get_conversation_store),
) -> GenieChatResponse:
    if not _CONVERSATION_ID.fullmatch(conversation_id):
        raise CommerceError(404, "Conversation not found")
    return read_conversation(store, user.id, conversation_id)
