from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from backend.app.genie.idempotency import IdempotencyStore, request_fingerprint
from backend.app.genie.memory import ConversationStore
from backend.app.genie.tool_journal import ToolJournal
from tests.conftest import bind_test_genie_state


def _register(client, email: str):
    response = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "correct-horse",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 5000,
            "address": "12 MG Road",
            "lat": 12.9716,
            "lng": 77.5946,
        },
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _chat(client, headers, message: str, conversation_id: str | None = None, key: str = "persist-key"):
    body = {"message": message}
    if conversation_id is not None:
        body["conversation_id"] = conversation_id
    return client.post(
        "/api/genie/chat",
        headers={**headers, "Idempotency-Key": key},
        json=body,
    )


def _rebind(client, engine) -> None:
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    bind_test_genie_state(client.app, factory)


def test_conversation_history_survives_a_new_store(client, engine):
    headers = _register(client, "persist-history@example.com")
    created = _chat(client, headers, "remember dosa", key="persist-history")
    assert created.status_code == 200
    conversation_id = created.json()["conversation_id"]
    user_id = client.get("/api/profile", headers=headers).json()["user_id"]

    _rebind(client, engine)
    restored = client.app.state.genie_store.get_owned(conversation_id, user_id)
    assert [message.content for message in restored.messages] == [
        "remember dosa",
        "Fake Genie reply",
    ]

    stranger = _register(client, "persist-stranger@example.com")
    stolen = client.get(f"/api/genie/conversations/{conversation_id}", headers=stranger)
    assert stolen.status_code == 404

    continued = _chat(
        client,
        headers,
        "make it two",
        conversation_id,
        key="persist-history-2",
    )
    assert continued.status_code == 200
    assert [item["content"] for item in continued.json()["messages"]] == [
        "remember dosa",
        "Fake Genie reply",
        "make it two",
        "Fake Genie reply",
    ]


def test_idempotency_retry_survives_a_new_store(client, engine):
    headers = _register(client, "persist-idem@example.com")
    first = _chat(client, headers, "hello", key="persist-retry")
    assert first.status_code == 200

    _rebind(client, engine)
    retry = _chat(client, headers, "hello", key="persist-retry")
    assert retry.status_code == 200
    assert retry.json() == first.json()
    stored = client.app.state.genie_store.snapshot(first.json()["conversation_id"])
    assert stored is not None
    assert [message.content for message in stored.messages] == ["hello", "Fake Genie reply"]


def test_tool_journal_survives_a_new_store(client, engine):
    headers = _register(client, "persist-journal@example.com")
    created = _chat(client, headers, "hello", key="persist-journal")
    conversation_id = created.json()["conversation_id"]
    user_id = client.get("/api/profile", headers=headers).json()["user_id"]
    journal = client.app.state.genie_tool_journal
    journal.mark_started(
        user_id=user_id,
        conversation_id=conversation_id,
        idempotency_key="persist-journal",
        call_identity="call-1",
        fingerprint="a" * 64,
        tool_name="add_to_cart",
    )
    journal.mark_completed(
        user_id=user_id,
        conversation_id=conversation_id,
        idempotency_key="persist-journal",
        call_identity="call-1",
        fingerprint="a" * 64,
        tool_name="add_to_cart",
        result={"data": {"dish_id": "D0001"}},
    )

    factory = sessionmaker(bind=engine, expire_on_commit=False)
    restored = ToolJournal(session_factory=factory).lookup(
        user_id=user_id,
        conversation_id=conversation_id,
        idempotency_key="persist-journal",
        call_identity="call-1",
        fingerprint="a" * 64,
    )
    assert restored is not None
    assert restored.status == "completed"
    assert restored.result == {"data": {"dish_id": "D0001"}}


def test_started_journal_entry_is_visible_after_restart(client, engine):
    headers = _register(client, "persist-started@example.com")
    created = _chat(client, headers, "hello", key="persist-started")
    conversation_id = created.json()["conversation_id"]
    user_id = client.get("/api/profile", headers=headers).json()["user_id"]
    client.app.state.genie_tool_journal.mark_started(
        user_id=user_id,
        conversation_id=conversation_id,
        idempotency_key="persist-started",
        call_identity="call-started",
        fingerprint="b" * 64,
        tool_name="place_order",
    )

    factory = sessionmaker(bind=engine, expire_on_commit=False)
    restored = ToolJournal(session_factory=factory).lookup(
        user_id=user_id,
        conversation_id=conversation_id,
        idempotency_key="persist-started",
        call_identity="call-started",
        fingerprint="b" * 64,
    )
    assert restored is not None
    assert restored.status == "started"


def test_fresh_stores_read_the_same_database_rows(client, engine):
    headers = _register(client, "persist-rows@example.com")
    first = _chat(client, headers, "hello", key="persist-rows")
    user_id = client.get("/api/profile", headers=headers).json()["user_id"]
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    store = ConversationStore(ttl_minutes=30, max_messages=20, session_factory=factory)
    idempotency = IdempotencyStore(ttl_minutes=30, max_records=1000, session_factory=factory)
    conversation = store.get_owned(first.json()["conversation_id"], user_id)
    cached = idempotency.get(user_id, "persist-rows", request_fingerprint("hello", None))
    assert conversation.messages[-1].content == "Fake Genie reply"
    assert cached == first.json()
    with engine.connect() as connection:
        count = connection.execute(text("SELECT count(*) FROM genie_conversations")).scalar_one()
    assert count == 1
