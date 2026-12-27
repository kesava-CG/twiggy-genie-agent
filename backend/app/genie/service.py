"""Genie chat orchestration, conversation memory and confirmation invalidation."""

from backend.app.errors import CommerceError
from backend.app.genie.currency import normalize_inr_amounts
from backend.app.genie.idempotency import IdempotencyStore, request_fingerprint
from backend.app.genie.memory import Conversation, ConversationStore
from backend.app.genie.orchestrator import GenieOrchestrator
from backend.app.genie.schemas import GenieChatRequest, GenieChatResponse, GenieMessageResponse
from backend.app.redact import redact

NOT_READY_DETAIL = "Genie orchestration is not ready"
READY_DETAIL = "Genie replied"


async def handle_chat(
    store: ConversationStore,
    idempotency: IdempotencyStore,
    user_id: str,
    body: GenieChatRequest,
    idempotency_key: str,
    *,
    token: str,
    orchestrator: GenieOrchestrator | None,
) -> GenieChatResponse:
    fingerprint = request_fingerprint(body.message, body.conversation_id, body.language_code)
    # Idempotency lock first, then the conversation lock. Both stay held until
    # the assistant reply and the idempotency result are stored.
    async with idempotency.async_lock_for(user_id, idempotency_key):
        cached = idempotency.get(user_id, idempotency_key, fingerprint)
        if cached is not None:
            return GenieChatResponse.model_validate(cached)
        conversation_id = _resolve_conversation_id(
            store,
            idempotency,
            user_id,
            body,
            idempotency_key,
            fingerprint,
        )
        async with store.async_lock_for(conversation_id, user_id):
            conversation = _record_user_message(
                store,
                idempotency,
                user_id,
                body,
                conversation_id,
                idempotency_key,
                fingerprint,
            )
            if conversation.messages and conversation.messages[-1].role == "assistant":
                response = _chat_response(conversation)
                idempotency.save(user_id, idempotency_key, fingerprint, response.model_dump())
                return response
            if orchestrator is None:
                raise CommerceError(503, "Genie is not configured")
            reply = normalize_inr_amounts(
                await orchestrator.run(
                    conversation=conversation,
                    token=token,
                    user_id=user_id,
                    idempotency_key=idempotency_key,
                    language_code=body.language_code,
                )
            )
            store.apply_ordering_state(conversation.id, user_id, conversation)
            response = _persist_assistant_reply(store, user_id, conversation.id, reply)
            idempotency.save(user_id, idempotency_key, fingerprint, response.model_dump())
            return response


def _resolve_conversation_id(
    store: ConversationStore,
    idempotency: IdempotencyStore,
    user_id: str,
    body: GenieChatRequest,
    idempotency_key: str,
    fingerprint: str,
) -> str:
    conversation_id = body.conversation_id or idempotency.bound_conversation(
        user_id, idempotency_key, fingerprint
    )
    if conversation_id is None:
        conversation_id = store.create(user_id).id
        idempotency.bind_conversation(user_id, idempotency_key, fingerprint, conversation_id)
        return conversation_id
    store.get_owned(conversation_id, user_id)
    return conversation_id


def _record_user_message(
    store: ConversationStore,
    idempotency: IdempotencyStore,
    user_id: str,
    body: GenieChatRequest,
    conversation_id: str,
    idempotency_key: str,
    fingerprint: str,
) -> Conversation:
    conversation = store.get_owned(conversation_id, user_id)
    cleaned = redact(body.message).strip() or "[redacted]"
    bound = idempotency.bound_conversation(user_id, idempotency_key, fingerprint) == conversation_id
    already_recorded = bound and _request_already_recorded(conversation, cleaned)
    if not already_recorded:
        with store.locked(conversation_id, user_id) as owned:
            store.append_message(owned, "user", body.message)
        conversation = store.get_owned(conversation_id, user_id)
    idempotency.bind_conversation(user_id, idempotency_key, fingerprint, conversation_id)
    return conversation


def _request_already_recorded(conversation: Conversation, cleaned: str) -> bool:
    messages = conversation.messages
    if not messages:
        return False
    if messages[-1].role == "user" and messages[-1].content == cleaned:
        return True
    return (
        len(messages) >= 2
        and messages[-1].role == "assistant"
        and messages[-2].role == "user"
        and messages[-2].content == cleaned
    )


def _persist_assistant_reply(
    store: ConversationStore,
    user_id: str,
    conversation_id: str,
    reply: str,
) -> GenieChatResponse:
    with store.locked(conversation_id, user_id) as conversation:
        store.append_message(conversation, "assistant", reply)
        if conversation.state not in {
            "awaiting_confirmation",
            "awaiting_reconfirmation",
            "ordered",
        }:
            conversation.state = (
                "awaiting_clarification" if reply.strip().endswith("?") else "collecting"
            )
        conversation.pending_clarification = (
            reply if conversation.state == "awaiting_clarification" else None
        )
        return _chat_response(conversation)


def read_conversation(
    store: ConversationStore,
    user_id: str,
    conversation_id: str,
) -> GenieChatResponse:
    return _chat_response(store.get_owned(conversation_id, user_id))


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


def record_checkout_placement(
    request: object,
    user_id: str,
    confirmation_id: str,
    order_id: str,
) -> None:
    store = getattr(request.app.state, "genie_store", None)
    if store is None:
        return
    store.record_checkout_placement(user_id, confirmation_id, order_id)


def _chat_response(conversation: Conversation) -> GenieChatResponse:
    return GenieChatResponse(
        conversation_id=conversation.id,
        status="ok",
        detail=READY_DETAIL,
        state=conversation.state,
        messages=[
            GenieMessageResponse(
                role=message.role,
                content=normalize_inr_amounts(message.content),
            )
            for message in conversation.messages
        ],
    )
