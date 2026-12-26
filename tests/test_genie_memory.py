from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from itertools import count

from sqlalchemy import text

from backend.app.genie.idempotency import request_fingerprint
from backend.app.genie.service import invalidate_confirmation_after_cart_change
from backend.app.redact import redact

_KEY_COUNTER = count(1)


def _register(client, email: str, **overrides):
    body = {
        "email": email,
        "password": "correct-horse",
        "diet": "veg",
        "allergens": [],
        "city": "Bengaluru",
        "budget": 5000,
        "address": "12 MG Road",
        "lat": 12.9716,
        "lng": 77.5946,
    }
    body.update(overrides)
    response = client.post("/api/auth/register", json=body)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _chat(
    client,
    headers,
    message: str,
    conversation_id: str | None = None,
    idempotency_key: str | None = None,
):
    body = {"message": message}
    if conversation_id is not None:
        body["conversation_id"] = conversation_id
    request_headers = dict(headers)
    request_headers["Idempotency-Key"] = idempotency_key or f"chat-key-{next(_KEY_COUNTER):04d}"
    return client.post("/api/genie/chat", headers=request_headers, json=body)


def _seed_confirmation(client, headers, conversation_id: str) -> str:
    profile = client.get("/api/profile", headers=headers).json()
    store = client.app.state.genie_store
    with store.locked(conversation_id, profile["user_id"]) as conversation:
        conversation.state = "awaiting_confirmation"
        conversation.confirmation_id = "conf-from-preview"
        conversation.last_preview = {"total": 240}
        conversation.reconfirmation_required = False
    return profile["user_id"]


def test_genie_chat_requires_authentication(client):
    response = client.post(
        "/api/genie/chat",
        headers={"Idempotency-Key": "auth-missing-key"},
        json={"message": "order dosa"},
    )
    assert response.status_code == 401

    invalid = client.post(
        "/api/genie/chat",
        headers={"Authorization": "Bearer not-a-token", "Idempotency-Key": "auth-invalid-key"},
        json={"message": "order dosa"},
    )
    assert invalid.status_code == 401


def test_genie_chat_creates_a_conversation_and_returns_not_ready(client):
    headers = _register(client, "genie-create@example.com")
    response = _chat(client, headers, "order a masala dosa")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["detail"] == "Genie replied"
    assert body["state"] == "collecting"
    assert body["conversation_id"]
    assert body["messages"] == [
        {"role": "user", "content": "order a masala dosa"},
        {"role": "assistant", "content": "Fake Genie reply"},
    ]
    assert "user_id" not in body
    assert "token" not in response.text.lower()


def test_genie_chat_rejects_client_supplied_user_id(client):
    headers = _register(client, "genie-userid@example.com")
    headers["Idempotency-Key"] = "userid-forbidden"
    response = client.post(
        "/api/genie/chat",
        headers=headers,
        json={"message": "hello", "user_id": "someone-else"},
    )
    assert response.status_code == 422


def test_genie_chat_keeps_message_history_for_the_owner(client):
    headers = _register(client, "genie-history@example.com")
    first = _chat(client, headers, "find a dosa place")
    conversation_id = first.json()["conversation_id"]
    second = _chat(client, headers, "make it two", conversation_id)
    assert second.status_code == 200
    assert second.json()["conversation_id"] == conversation_id
    assert [item["content"] for item in second.json()["messages"]] == [
        "find a dosa place",
        "Fake Genie reply",
        "make it two",
        "Fake Genie reply",
    ]


def test_genie_chat_rejects_another_users_conversation(client):
    owner = _register(client, "genie-owner@example.com")
    stranger = _register(client, "genie-stranger@example.com")
    created = _chat(client, owner, "private order")
    conversation_id = created.json()["conversation_id"]

    stolen = _chat(client, stranger, "show me that cart", conversation_id)
    assert stolen.status_code == 404
    assert stolen.json()["detail"] == "Conversation not found"
    assert "private order" not in stolen.text

    owner_again = _chat(client, owner, "still mine", conversation_id)
    assert owner_again.status_code == 200
    assert [item["content"] for item in owner_again.json()["messages"]] == [
        "private order",
        "Fake Genie reply",
        "still mine",
        "Fake Genie reply",
    ]


def test_genie_chat_rejects_missing_and_invalid_conversation_ids(client):
    headers = _register(client, "genie-ids@example.com")
    missing = _chat(client, headers, "hello", "missingconversationid01")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Conversation not found"

    invalid = client.post(
        "/api/genie/chat",
        headers={**headers, "Idempotency-Key": "invalid-conversation"},
        json={"message": "hello", "conversation_id": "bad id"},
    )
    assert invalid.status_code == 422


def test_genie_conversation_expires_and_is_cleared(client, engine):
    headers = _register(client, "genie-ttl@example.com")
    created = _chat(client, headers, "remember this")
    conversation_id = created.json()["conversation_id"]
    store = client.app.state.genie_store
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE genie_conversations SET expires_at = :expires_at WHERE id = :conversation_id"
            ),
            {
                "expires_at": datetime.now(UTC) - timedelta(seconds=1),
                "conversation_id": conversation_id,
            },
        )

    expired = _chat(client, headers, "are you there", conversation_id)
    assert expired.status_code == 404
    assert store.snapshot(conversation_id) is None


def test_genie_history_is_bounded(client):
    headers = _register(client, "genie-bound@example.com")
    store = client.app.state.genie_store
    store.max_messages = 3
    first = _chat(client, headers, "one")
    conversation_id = first.json()["conversation_id"]
    _chat(client, headers, "two", conversation_id)
    _chat(client, headers, "three", conversation_id)
    last = _chat(client, headers, "four", conversation_id)
    stored = store.snapshot(conversation_id)
    assert stored is not None
    assert len(stored.messages) <= 3
    assert last.json()["messages"][-1] == {"role": "assistant", "content": "Fake Genie reply"}
    assert any(item["content"] == "four" for item in last.json()["messages"])


def test_genie_conversation_updates_are_serialized(client):
    headers = _register(client, "genie-lock@example.com")
    created = _chat(client, headers, "start")
    conversation_id = created.json()["conversation_id"]

    def send(index: int) -> int:
        response = _chat(client, headers, f"msg-{index}", conversation_id)
        return response.status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        statuses = list(pool.map(send, range(8)))
    assert statuses == [200] * 8

    stored = client.app.state.genie_store.snapshot(conversation_id)
    assert stored is not None
    contents = [message.content for message in stored.messages]
    assert contents[0] == "start"
    assert contents[1] == "Fake Genie reply"
    user_messages = [item for item in contents if item.startswith("msg-")]
    assert sorted(user_messages) == [f"msg-{index}" for index in range(8)]
    assert contents.count("Fake Genie reply") == 9
    assert len(contents) == 18


def test_cart_change_invalidates_stored_confirmation(client):
    headers = _register(client, "genie-confirm@example.com")
    created = _chat(client, headers, "preview please")
    conversation_id = created.json()["conversation_id"]
    store = client.app.state.genie_store
    user_id = _seed_confirmation(client, headers, conversation_id)

    updated = invalidate_confirmation_after_cart_change(store, conversation_id, user_id)
    assert updated.confirmation_id is None
    assert updated.last_preview is None
    assert updated.reconfirmation_required is False
    assert updated.state == "collecting"


def test_genie_history_does_not_store_bearer_tokens(client):
    headers = _register(client, "genie-secret@example.com")
    token = headers["Authorization"].split(" ", 1)[1]
    response = _chat(client, headers, f"use this Bearer {token}")
    assert response.status_code == 200
    stored = response.json()["messages"][0]["content"]
    assert token not in stored
    assert "Bearer [redacted]" in stored


def test_genie_chat_requires_idempotency_key(client):
    headers = _register(client, "genie-idem-missing@example.com")
    response = client.post("/api/genie/chat", headers=headers, json={"message": "hello"})
    assert response.status_code == 422
    assert response.json()["detail"] == "Idempotency-Key is required"


def test_genie_chat_retry_with_same_idempotency_key_does_not_duplicate(client):
    headers = _register(client, "genie-idem-retry@example.com")
    first = _chat(client, headers, "hello", idempotency_key="retry-key-1")
    retry = _chat(client, headers, "hello", idempotency_key="retry-key-1")
    assert first.status_code == 200
    assert retry.status_code == 200
    assert retry.json() == first.json()
    conversation_id = first.json()["conversation_id"]
    stored = client.app.state.genie_store.snapshot(conversation_id)
    assert stored is not None
    assert [message.content for message in stored.messages] == ["hello", "Fake Genie reply"]


def test_genie_chat_new_message_needs_a_new_idempotency_key(client):
    headers = _register(client, "genie-idem-new@example.com")
    first = _chat(client, headers, "hello", idempotency_key="same-key-reuse")
    conversation_id = first.json()["conversation_id"]
    conflict = _chat(
        client,
        headers,
        "a different message",
        conversation_id,
        idempotency_key="same-key-reuse",
    )
    assert conflict.status_code == 409
    second = _chat(client, headers, "a different message", conversation_id)
    assert second.status_code == 200
    assert [item["content"] for item in second.json()["messages"]] == [
        "hello",
        "Fake Genie reply",
        "a different message",
        "Fake Genie reply",
    ]


def test_genie_idempotency_keys_are_bound_to_the_authenticated_user(client):
    owner = _register(client, "genie-idem-owner@example.com")
    stranger = _register(client, "genie-idem-stranger@example.com")
    owner_chat = _chat(client, owner, "owner message", idempotency_key="shared-key-01")
    stranger_chat = _chat(client, stranger, "stranger message", idempotency_key="shared-key-01")
    assert owner_chat.status_code == 200
    assert stranger_chat.status_code == 200
    assert owner_chat.json()["conversation_id"] != stranger_chat.json()["conversation_id"]
    assert stranger_chat.json()["messages"] == [
        {"role": "user", "content": "stranger message"},
        {"role": "assistant", "content": "Fake Genie reply"},
    ]


def test_expired_idempotency_record_is_cleaned_up_and_treated_as_new(client, engine):
    headers = _register(client, "genie-idem-expire@example.com")
    first = _chat(client, headers, "hello", idempotency_key="expire-key-01")
    assert first.status_code == 200
    original_id = first.json()["conversation_id"]
    user_id = client.get("/api/profile", headers=headers).json()["user_id"]
    store = client.app.state.genie_idempotency
    fingerprint = request_fingerprint("hello", None)
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                UPDATE genie_idempotency_records
                SET expires_at = :expires_at
                WHERE user_id = :user_id AND idempotency_key = :idempotency_key
                """
            ),
            {
                "expires_at": datetime.now(UTC) - timedelta(seconds=1),
                "user_id": user_id,
                "idempotency_key": "expire-key-01",
            },
        )

    assert store.get(user_id, "expire-key-01", fingerprint) is None
    with engine.connect() as connection:
        remaining = connection.execute(
            text(
                """
                SELECT 1 FROM genie_idempotency_records
                WHERE user_id = :user_id AND idempotency_key = :idempotency_key
                """
            ),
            {"user_id": user_id, "idempotency_key": "expire-key-01"},
        ).first()
    assert remaining is None

    retry = _chat(client, headers, "hello", idempotency_key="expire-key-01")
    assert retry.status_code == 200
    assert retry.json()["conversation_id"] != original_id
    assert retry.json()["messages"] == [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "Fake Genie reply"},
    ]

    original = client.app.state.genie_store.snapshot(original_id)
    assert original is not None
    assert [message.content for message in original.messages] == ["hello", "Fake Genie reply"]
    created = client.app.state.genie_store.snapshot(retry.json()["conversation_id"])
    assert created is not None
    assert [message.content for message in created.messages] == ["hello", "Fake Genie reply"]
    cached = store.get(user_id, "expire-key-01", fingerprint)
    assert cached is not None
    assert cached["conversation_id"] == retry.json()["conversation_id"]


def test_concurrent_duplicate_idempotency_keys_append_once(client):
    headers = _register(client, "genie-idem-concurrent@example.com")

    def send(_index: int):
        return _chat(client, headers, "retry me", idempotency_key="concurrent-key")

    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(send, range(8)))
    assert {response.status_code for response in responses} == {200}
    conversation_ids = {response.json()["conversation_id"] for response in responses}
    assert len(conversation_ids) == 1
    stored = client.app.state.genie_store.snapshot(conversation_ids.pop())
    assert stored is not None
    assert [message.content for message in stored.messages] == [
        "retry me",
        "Fake Genie reply",
    ]


def test_successful_cart_mutations_invalidate_confirmations(client):
    headers = _register(client, "genie-cart-ok@example.com")
    created = _chat(client, headers, "preview please")
    conversation_id = created.json()["conversation_id"]
    store = client.app.state.genie_store

    _seed_confirmation(client, headers, conversation_id)
    added = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0001", "quantity": 1},
    )
    assert added.status_code == 200
    after_add = store.snapshot(conversation_id)
    assert after_add is not None
    assert after_add.confirmation_id is None
    assert after_add.last_preview is None
    assert after_add.state == "collecting"

    _seed_confirmation(client, headers, conversation_id)
    patched = client.patch("/api/cart/items/D0001", headers=headers, json={"quantity": 2})
    assert patched.status_code == 200
    after_patch = store.snapshot(conversation_id)
    assert after_patch is not None
    assert after_patch.confirmation_id is None

    _seed_confirmation(client, headers, conversation_id)
    deleted = client.delete("/api/cart/items/D0001", headers=headers)
    assert deleted.status_code == 200
    after_delete = store.snapshot(conversation_id)
    assert after_delete is not None
    assert after_delete.confirmation_id is None
    assert after_delete.state == "collecting"


def test_failed_cart_mutation_does_not_invalidate_confirmation(client):
    headers = _register(client, "genie-cart-fail@example.com", diet="veg", allergens=["peanut"])
    created = _chat(client, headers, "preview please")
    conversation_id = created.json()["conversation_id"]
    _seed_confirmation(client, headers, conversation_id)

    denied = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0002", "quantity": 1},
    )
    assert denied.status_code == 409
    stored = client.app.state.genie_store.snapshot(conversation_id)
    assert stored is not None
    assert stored.confirmation_id == "conf-from-preview"
    assert stored.last_preview == {"total": 240}
    assert stored.state == "awaiting_confirmation"


def test_redact_raw_prefixed_and_ordinary_dotted_text():
    raw = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1c2VyLTEifQ.signature"
    prefixed = f"Bearer {raw}"
    ordinary = "Please keep version 1.2.3 and dish spice.level.high"
    assert raw not in redact(raw)
    assert "[redacted-jwt]" in redact(raw)
    assert raw not in redact(prefixed)
    assert "Bearer [redacted]" in redact(prefixed)
    assert redact(ordinary) == ordinary
