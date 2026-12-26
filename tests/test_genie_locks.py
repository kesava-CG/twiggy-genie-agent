"""Stage 2: same-conversation chat requests run one at a time, end to end."""

from __future__ import annotations

import asyncio
import json
from itertools import count

import pytest
from starlette.requests import ClientDisconnect

from backend.app.errors import CommerceError
from backend.app.genie.fake_llm import FakeLlmProvider
from backend.app.genie.llm_tools import LlmTurnResult, ToolProposal
from backend.app.genie.mcp_client import GenieMcpClient
from backend.app.genie.orchestrator import GenieOrchestrator
from backend.app.genie.schemas import GenieChatRequest
from backend.app.genie.service import handle_chat

_KEY_COUNTER = count(1)
_TIMEOUT = 10


def _register(client, email: str) -> dict[str, str]:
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


def _start_conversation(client, headers) -> str:
    response = client.post(
        "/api/genie/chat",
        headers={**headers, "Idempotency-Key": f"lock-seed-{next(_KEY_COUNTER):04d}"},
        json={"message": "start"},
    )
    assert response.status_code == 200, response.text
    return response.json()["conversation_id"]


def _user_id(client, headers) -> str:
    return client.get("/api/profile", headers=headers).json()["user_id"]


class _Overlap:
    """Count how many chat turns are inside the model at the same time."""

    def __init__(self, wait_for: int = 1) -> None:
        self.active = 0
        self.peak = 0
        self.wait_for = wait_for
        self.together = asyncio.Event()

    async def hold(self) -> None:
        self.active += 1
        self.peak = max(self.peak, self.active)
        if self.active >= self.wait_for:
            self.together.set()
        try:
            # Stay inside the turn until the expected overlap is observed, or until
            # the wait expires. A serialized conversation never reaches wait_for=2.
            try:
                await asyncio.wait_for(self.together.wait(), timeout=8)
            except TimeoutError:
                pass
        finally:
            self.active -= 1


def _text_turn(text: str = "Fake Genie reply") -> LlmTurnResult:
    return LlmTurnResult(kind="text", text=text, model="fake-llm", finish_reason="STOP")


class _OverlapLlm(FakeLlmProvider):
    def __init__(self, overlap: _Overlap) -> None:
        super().__init__()
        self._overlap = overlap

    async def generate_turn(self, request):
        self.turn_requests.append(request)
        await self._overlap.hold()
        return _text_turn()


class _GatedLlm(FakeLlmProvider):
    """Hold the first turn until the test releases it, then answer normally."""

    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = 0

    async def generate_turn(self, request):
        self.turn_requests.append(request)
        self.calls += 1
        if self.calls == 1:
            self.started.set()
            await self.release.wait()
        return _text_turn()


class _AsgiChat:
    """Send overlapping chat requests through the app on one event loop."""

    def __init__(self, app) -> None:
        self.app = app

    async def post(
        self,
        headers: dict[str, str],
        message: str,
        *,
        key: str,
        conversation_id: str | None = None,
    ) -> tuple[int, dict]:
        body = {"message": message}
        if conversation_id is not None:
            body["conversation_id"] = conversation_id
        payload = json.dumps(body).encode()
        request_headers = [
            (b"host", b"testserver"),
            (b"content-type", b"application/json"),
            (b"authorization", headers["Authorization"].encode()),
            (b"idempotency-key", key.encode()),
        ]
        status = 0
        chunks: list[bytes] = []
        delivered = False

        async def receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": payload, "more_body": False}
            await asyncio.Event().wait()
            return {"type": "http.disconnect"}

        async def send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))

        await self.app(
            {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "POST",
                "scheme": "http",
                "path": "/api/genie/chat",
                "raw_path": b"/api/genie/chat",
                "query_string": b"",
                "headers": request_headers,
                "client": ("127.0.0.1", 50000),
                "server": ("testserver", 80),
            },
            receive,
            send,
        )
        text = b"".join(chunks).decode()
        return status, json.loads(text) if text else {}


def _run(coro):
    return asyncio.run(coro)


def test_same_conversation_requests_with_different_keys_run_one_at_a_time(client):
    headers = _register(client, "lock-serial@example.com")
    conversation_id = _start_conversation(client, headers)
    overlap = _Overlap()
    client.app.state.genie_llm = _OverlapLlm(overlap)
    chat = _AsgiChat(client.app)

    async def scenario():
        first = asyncio.create_task(
            chat.post(headers, "first question", key="lock-serial-a", conversation_id=conversation_id)
        )
        second = asyncio.create_task(
            chat.post(headers, "second question", key="lock-serial-b", conversation_id=conversation_id)
        )
        return await asyncio.gather(first, second)

    results = _run(scenario())
    assert [status for status, _body in results] == [200, 200]
    assert overlap.peak == 1
    stored = client.app.state.genie_store.snapshot(conversation_id)
    assert stored is not None
    contents = [message.content for message in stored.messages]
    assert contents[0] == "start"
    assert contents[1] == "Fake Genie reply"
    # Each later user message is followed by its own assistant reply.
    tail = contents[2:]
    assert tail[0] in {"first question", "second question"}
    assert tail[1] == "Fake Genie reply"
    assert tail[2] in {"first question", "second question"}
    assert tail[2] != tail[0]
    assert tail[3] == "Fake Genie reply"
    assert [message.role for message in stored.messages] == [
        "user",
        "assistant",
        "user",
        "assistant",
        "user",
        "assistant",
    ]


def test_same_conversation_cart_additions_do_not_overlap(client, monkeypatch):
    headers = _register(client, "lock-cart@example.com")
    conversation_id = _start_conversation(client, headers)
    active = 0
    peak = 0
    original = GenieMcpClient.call_tool

    async def tracking_call_tool(self, name, arguments=None):
        nonlocal active, peak
        if name != "add_to_cart":
            return await original(self, name, arguments)
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(0.2)
            return await original(self, name, arguments)
        finally:
            active -= 1

    monkeypatch.setattr(GenieMcpClient, "call_tool", tracking_call_tool)

    class _AddLlm(FakeLlmProvider):
        async def generate_turn(self, request):
            if request.function_responses:
                return LlmTurnResult(
                    kind="text",
                    text="Added.",
                    model="fake-llm",
                    finish_reason="STOP",
                )
            return LlmTurnResult(
                kind="tool_calls",
                model="fake-llm",
                finish_reason="STOP",
                proposals=(
                    ToolProposal(
                        name="add_to_cart",
                        arguments={"dish_id": "D0001", "quantity": 1},
                        call_id="add",
                    ),
                ),
            )

    client.app.state.genie_llm = _AddLlm()
    chat = _AsgiChat(client.app)

    async def scenario():
        return await asyncio.gather(
            chat.post(headers, "add one", key="lock-cart-a", conversation_id=conversation_id),
            chat.post(headers, "add another", key="lock-cart-b", conversation_id=conversation_id),
        )

    results = _run(scenario())
    assert [status for status, _body in results] == [200, 200]
    assert peak == 1
    cart = client.get("/api/cart", headers=headers).json()
    assert cart["items"][0]["quantity"] == 2


def test_different_conversations_still_run_at_the_same_time(client):
    headers = _register(client, "lock-parallel@example.com")
    first_id = _start_conversation(client, headers)
    second_id = _start_conversation(client, headers)
    overlap = _Overlap(wait_for=2)
    client.app.state.genie_llm = _OverlapLlm(overlap)
    chat = _AsgiChat(client.app)

    async def scenario():
        return await asyncio.gather(
            chat.post(headers, "one", key="lock-parallel-a", conversation_id=first_id),
            chat.post(headers, "two", key="lock-parallel-b", conversation_id=second_id),
        )

    results = _run(scenario())
    assert [status for status, _body in results] == [200, 200]
    assert overlap.peak == 2


def test_same_key_concurrent_retries_do_not_duplicate_messages(client):
    headers = _register(client, "lock-retry@example.com")
    conversation_id = _start_conversation(client, headers)
    gate = _GatedLlm()
    client.app.state.genie_llm = gate
    chat = _AsgiChat(client.app)

    async def scenario():
        first = asyncio.create_task(
            chat.post(headers, "retry me", key="lock-retry-key", conversation_id=conversation_id)
        )
        await asyncio.wait_for(gate.started.wait(), timeout=_TIMEOUT)
        second = asyncio.create_task(
            chat.post(headers, "retry me", key="lock-retry-key", conversation_id=conversation_id)
        )
        await asyncio.sleep(0.05)
        gate.release.set()
        return await asyncio.gather(first, second)

    results = _run(scenario())
    assert [status for status, _body in results] == [200, 200]
    assert results[0][1] == results[1][1]
    stored = client.app.state.genie_store.snapshot(conversation_id)
    assert stored is not None
    assert [message.content for message in stored.messages] == [
        "start",
        "Fake Genie reply",
        "retry me",
        "Fake Genie reply",
    ]


def test_cancellation_releases_both_locks_and_the_next_request_proceeds(client):
    headers = _register(client, "lock-cancel@example.com")
    conversation_id = _start_conversation(client, headers)
    user_id = _user_id(client, headers)
    gate = _GatedLlm()
    client.app.state.genie_llm = gate
    store = client.app.state.genie_store
    idempotency = client.app.state.genie_idempotency
    orchestrator = GenieOrchestrator(gate, client.app.state.genie_tool_journal, app=client.app)
    token = headers["Authorization"].split(" ", 1)[1]

    async def scenario():
        task = asyncio.create_task(
            handle_chat(
                store,
                idempotency,
                user_id,
                GenieChatRequest(message="please wait", conversation_id=conversation_id),
                "lock-cancel-key",
                token=token,
                orchestrator=orchestrator,
            )
        )
        await asyncio.wait_for(gate.started.wait(), timeout=_TIMEOUT)
        assert idempotency.async_lock_for(user_id, "lock-cancel-key").locked()
        assert store.async_lock_for(conversation_id, user_id).locked()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not idempotency.async_lock_for(user_id, "lock-cancel-key").locked()
        assert not store.async_lock_for(conversation_id, user_id).locked()
        gate.release.set()
        return await handle_chat(
            store,
            idempotency,
            user_id,
            GenieChatRequest(message="continue please", conversation_id=conversation_id),
            "lock-cancel-next",
            token=token,
            orchestrator=orchestrator,
        )

    response = _run(scenario())
    assert response.messages[-1].content == "Fake Genie reply"
    assert response.messages[-2].content == "continue please"


def test_locks_are_released_after_a_timeout(client):
    headers = _register(client, "lock-timeout@example.com")
    conversation_id = _start_conversation(client, headers)
    user_id = _user_id(client, headers)
    from backend.app.genie.llm_errors import GenieLlmTimeoutError

    client.app.state.genie_llm = FakeLlmProvider(
        error=GenieLlmTimeoutError("Gemini request timed out")
    )
    store = client.app.state.genie_store
    idempotency = client.app.state.genie_idempotency
    orchestrator = GenieOrchestrator(
        client.app.state.genie_llm,
        client.app.state.genie_tool_journal,
        app=client.app,
    )

    async def scenario():
        with pytest.raises(CommerceError) as caught:
            await handle_chat(
                store,
                idempotency,
                user_id,
                GenieChatRequest(message="time out", conversation_id=conversation_id),
                "lock-timeout-key",
                token=headers["Authorization"].split(" ", 1)[1],
                orchestrator=orchestrator,
            )
        return caught.value

    error = _run(scenario())
    assert error.status_code == 504
    assert not idempotency.async_lock_for(user_id, "lock-timeout-key").locked()
    assert not store.async_lock_for(conversation_id, user_id).locked()


def test_chat_lifecycle_does_not_hold_a_threading_lock_across_await(client, monkeypatch):
    headers = _register(client, "lock-thread@example.com")
    conversation_id = _start_conversation(client, headers)
    held_during_await = []
    original = FakeLlmProvider.generate_turn

    async def watching_generate(self, request):
        store = client.app.state.genie_store
        idempotency = client.app.state.genie_idempotency
        held_during_await.append(
            store._guard.locked()
            or any(lock.locked() for lock in store._locks.values())
            or idempotency._guard.locked()
            or any(lock.locked() for lock in idempotency._locks.values())
        )
        return await original(self, request)

    monkeypatch.setattr(FakeLlmProvider, "generate_turn", watching_generate)
    response = client.post(
        "/api/genie/chat",
        headers={**headers, "Idempotency-Key": "lock-thread-key"},
        json={"message": "check locks", "conversation_id": conversation_id},
    )
    assert response.status_code == 200
    assert held_during_await == [False]


def test_disconnect_releases_locks(client):
    headers = _register(client, "lock-disconnect@example.com")
    conversation_id = _start_conversation(client, headers)
    user_id = _user_id(client, headers)
    gate = _GatedLlm()
    client.app.state.genie_llm = gate
    chat = _AsgiChat(client.app)

    async def scenario():
        task = asyncio.create_task(
            chat.post(
                headers,
                "disconnect me",
                key="lock-disconnect-key",
                conversation_id=conversation_id,
            )
        )
        await asyncio.wait_for(gate.started.wait(), timeout=_TIMEOUT)
        task.cancel()
        with pytest.raises((asyncio.CancelledError, ClientDisconnect)):
            await task
        await asyncio.sleep(0)
        store = client.app.state.genie_store
        idempotency = client.app.state.genie_idempotency
        assert not idempotency.async_lock_for(user_id, "lock-disconnect-key").locked()
        assert not store.async_lock_for(conversation_id, user_id).locked()

    _run(scenario())
    # The cancelled turn is still inside the model until it is released.
    gate.release.set()
