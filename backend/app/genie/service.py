"""Genie chat service boundary. Orchestration is added in a later task."""

from backend.app.genie.idempotency import IdempotencyStore, request_fingerprint
from backend.app.genie.memory import Conversation, ConversationStore
from backend.app.genie.schemas import GenieChatRequest, GenieChatResponse, GenieMessageResponse

NOT_READY_DETAIL = "Genie orchestration is not ready"


def handle_chat(
    store: ConversationStore,
    idempotency: IdempotencyStore,
    user_id: str,
    body: GenieChatRequest,
    idempotency_key: str,
) -> GenieChatResponse:
    fingerprint = request_fingerprint(body.message, body.conversation_id)
    lock = idempotency.lock_for(user_id, idempotency_key)
    with lock:
        cached = idempotency.get(user_id, idempotency_key, fingerprint)
        if cached is not None:
            return GenieChatResponse.model_validate(cached)
        response = _persist_user_message(store, user_id, body)
        idempotency.save(user_id, idempotency_key, fingerprint, response.model_dump())
        return response


def _persist_user_message(
    store: ConversationStore,
    user_id: str,
    body: GenieChatRequest,
) -> GenieChatResponse:
    if body.conversation_id is None:
        created = store.create(user_id)
        conversation_id = created.id
    else:
        conversation_id = body.conversation_id

    with store.locked(conversation_id, user_id) as conversation:
        store.append_message(conversation, "user", body.message)
        return _not_ready_response(conversation)


def invalidate_confirmation_after_cart_change(
    store: ConversationStore,
    conversation_id: str,
    user_id: str,
) -> Conversation:
    with store.locked(conversation_id, user_id) as conversation:
        store.invalidate_confirmation(conversation)
        return store.get_owned(conversation_id, user_id)


def invalidate_confirmations_after_cart_change(request: object, user_id: str) -> None:
    store = getattr(request.app.state, "genie_store", None)
    if store is None:
        return
    store.invalidate_confirmations_for_user(user_id)


def _not_ready_response(conversation: Conversation) -> GenieChatResponse:
    return GenieChatResponse(
        conversation_id=conversation.id,
        status="not_ready",
        detail=NOT_READY_DETAIL,
        state=conversation.state,
        messages=[
            GenieMessageResponse(role=message.role, content=message.content)
            for message in conversation.messages
        ],
    )
