"""Authenticated Genie chat route."""

import re

from fastapi import APIRouter, Depends, Header, Request

from backend.app.deps import get_current_user
from backend.app.errors import CommerceError
from backend.app.genie.idempotency import IDEMPOTENCY_KEY_PATTERN, IdempotencyStore
from backend.app.genie.memory import ConversationStore
from backend.app.genie.schemas import GenieChatRequest, GenieChatResponse
from backend.app.genie.service import handle_chat
from backend.app.models import User

router = APIRouter()
_IDEMPOTENCY_KEY = re.compile(IDEMPOTENCY_KEY_PATTERN)


def get_conversation_store(request: Request) -> ConversationStore:
    return request.app.state.genie_store


def get_idempotency_store(request: Request) -> IdempotencyStore:
    return request.app.state.genie_idempotency


@router.post("/api/genie/chat", response_model=GenieChatResponse)
def genie_chat(
    body: GenieChatRequest,
    user: User = Depends(get_current_user),
    store: ConversationStore = Depends(get_conversation_store),
    idempotency: IdempotencyStore = Depends(get_idempotency_store),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> GenieChatResponse:
    if idempotency_key is None or not _IDEMPOTENCY_KEY.fullmatch(idempotency_key):
        raise CommerceError(422, "Idempotency-Key is required")
    return handle_chat(store, idempotency, user.id, body, idempotency_key)
