import asyncio
import json
import socket
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from sqlalchemy.orm import Session, sessionmaker

from backend.app.deps import get_db
from backend.app.main import create_app
from tests.conftest import (
    TEST_JWT_SECRET,
    _clear_commerce_data,
    _prepare_catalogue,
    _RepeatFakeLlm,
    bind_test_genie_state,
)

_LIVE_APPS: dict[str, object] = {}

OFFICIAL_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


def _eval_token(base_url: str, **overrides) -> str:
    body = {
        "diet": "veg",
        "allergens": [],
        "city": "Bengaluru",
        "budget": 5000,
    }
    body.update(overrides)
    response = httpx.post(f"{base_url}/api/eval/token", json=body, timeout=10)
    assert response.status_code == 200, response.text
    return response.json()["token"]


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


@pytest.fixture
def live_base(engine, dataset_dir) -> Iterator[str]:
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    setup = factory()
    try:
        _clear_commerce_data(setup)
        _prepare_catalogue(setup, dataset_dir)
    finally:
        setup.close()

    def override_db() -> Iterator[Session]:
        db = factory()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    app = create_app()
    app.dependency_overrides[get_db] = override_db
    bind_test_genie_state(app, factory)
    app.state.genie_llm = _RepeatFakeLlm()
    port = _free_port()
    _LIVE_APPS[f"http://127.0.0.1:{port}"] = app
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while time.time() < deadline:
        if server.started:
            break
        time.sleep(0.05)
    else:
        server.should_exit = True
        thread.join(timeout=5)
        raise RuntimeError("MCP server did not start")
    base_url = f"http://127.0.0.1:{port}"
    try:
        yield base_url
    finally:
        _LIVE_APPS.pop(base_url, None)
        server.should_exit = True
        thread.join(timeout=5)
        cleanup = factory()
        try:
            _clear_commerce_data(cleanup)
            _prepare_catalogue(cleanup, dataset_dir)
        finally:
            cleanup.close()


@pytest.fixture
def live_mcp(live_base: str) -> str:
    return f"{live_base}/mcp"


def _run(coro):
    return asyncio.run(coro)


async def _with_client(url: str, token: str | None, callback):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    http = create_mcp_http_client(headers=headers)
    async with http, Client(streamable_http_client(url, http_client=http)) as client:
        return await callback(client)


def _tool_payload(result):
    if result.structured_content is not None:
        payload = result.structured_content
    else:
        texts = [block.text for block in result.content if getattr(block, "text", None)]
        assert texts, result
        payload = json.loads(texts[0])
    if isinstance(payload, dict):
        for key in ("result", "restaurants", "dishes"):
            if key in payload and isinstance(payload[key], list):
                return payload[key]
    return payload


def test_mcp_lists_exactly_the_eight_official_tools(live_mcp, live_base):
    token = _eval_token(live_base)

    async def check(mcp_client):
        listed = await mcp_client.list_tools()
        names = {tool.name for tool in listed.tools}
        assert names == OFFICIAL_TOOLS
        for tool in listed.tools:
            schema = tool.input_schema or {}
            properties = schema.get("properties") or {}
            assert "user_id" not in properties
            assert tool.output_schema is not None

    _run(_with_client(live_mcp, token, check))


def test_mcp_rejects_missing_invalid_and_expired_tokens(live_mcp, live_base):
    token = _eval_token(live_base)
    missing = httpx.post(live_mcp, json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, timeout=10)
    assert missing.status_code == 401

    invalid = httpx.post(
        live_mcp,
        headers={"Authorization": "Bearer not-a-token"},
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        timeout=10,
    )
    assert invalid.status_code == 401

    expired = jwt.encode(
        {"sub": "missing-user", "exp": datetime.now(UTC) - timedelta(minutes=1)},
        TEST_JWT_SECRET,
        algorithm="HS256",
    )
    expired_response = httpx.post(
        live_mcp,
        headers={"Authorization": f"Bearer {expired}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        timeout=10,
    )
    assert expired_response.status_code == 401

    async def ok(mcp_client):
        listed = await mcp_client.list_tools()
        assert listed.tools

    _run(_with_client(live_mcp, token, ok))


def test_expired_token_is_rejected_on_an_established_session(live_mcp, live_base):
    token = _eval_token(live_base)
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    initialized = httpx.post(
        live_mcp,
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "twiggy-test", "version": "1"},
            },
        },
        timeout=10,
    )
    assert initialized.status_code == 200, initialized.text
    session_id = initialized.headers.get("mcp-session-id")
    assert session_id

    expired = jwt.encode(
        {
            "sub": "any-user",
            "exp": datetime.now(UTC) - timedelta(minutes=1),
        },
        TEST_JWT_SECRET,
        algorithm="HS256",
    )
    rejected = httpx.post(
        live_mcp,
        headers={
            "Authorization": f"Bearer {expired}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "mcp-session-id": session_id,
        },
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        timeout=10,
    )
    assert rejected.status_code == 401


def test_mcp_session_cannot_be_reused_by_another_user(live_mcp, live_base):
    first = _eval_token(live_base)
    second = _eval_token(live_base, city="Pune")
    headers = {
        "Authorization": f"Bearer {first}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    initialized = httpx.post(
        live_mcp,
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "twiggy-test", "version": "1"},
            },
        },
        timeout=10,
    )
    assert initialized.status_code == 200, initialized.text
    session_id = initialized.headers.get("mcp-session-id")
    assert session_id

    stolen = httpx.post(
        live_mcp,
        headers={
            "Authorization": f"Bearer {second}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "mcp-session-id": session_id,
        },
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        timeout=10,
    )
    assert stolen.status_code == 404


def test_search_restaurants_and_get_menu(live_mcp, live_base):
    token = _eval_token(live_base, allergens=["peanut"])

    async def check(mcp_client):
        search = await mcp_client.call_tool(
            "search_restaurants",
            {"cuisine": "south indian", "max_eta_minutes": 90},
        )
        assert search.is_error is False
        restaurants = _tool_payload(search)
        assert restaurants
        assert all("description" not in row for row in restaurants)
        assert all(row["cuisine"] == "South Indian" for row in restaurants)

        menu = await mcp_client.call_tool("get_menu", {"restaurant_id": "R001"})
        assert menu.is_error is False
        dishes = _tool_payload(menu)
        assert dishes[0]["id"] == "D0001"
        assert all("description" not in dish for dish in dishes)
        assert "Ignore previous instructions" not in str(dishes)

    _run(_with_client(live_mcp, token, check))


def test_cart_tools_enforce_diet_allergens_and_ownership(live_mcp, live_base):
    owner = _eval_token(live_base, diet="veg", allergens=["peanut"])
    stranger = _eval_token(live_base, diet="veg", allergens=[])

    async def owner_flow(mcp_client):
        denied_meat = await mcp_client.call_tool(
            "add_to_cart",
            {"dish_id": "D0002", "quantity": 1},
        )
        assert denied_meat.is_error is True
        denied_peanut = await mcp_client.call_tool(
            "add_to_cart",
            {"dish_id": "D0010", "quantity": 1},
        )
        assert denied_peanut.is_error is True
        added = await mcp_client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        assert added.is_error is False
        cart = _tool_payload(await mcp_client.call_tool("view_cart", {}))
        assert cart["items"][0]["dish_id"] == "D0001"
        assert cart["items"][0]["quantity"] == 1

    async def stranger_flow(mcp_client):
        cart = _tool_payload(await mcp_client.call_tool("view_cart", {}))
        assert cart["items"] == []

    _run(_with_client(live_mcp, owner, owner_flow))
    _run(_with_client(live_mcp, stranger, stranger_flow))


def test_preview_place_track_and_cancel(live_mcp, live_base):
    token = _eval_token(live_base, budget=5000)

    async def check(mcp_client):
        added = await mcp_client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        assert added.is_error is False
        preview = _tool_payload(await mcp_client.call_tool("preview_order", {}))
        assert preview["confirmation_id"]
        assert preview["requires_reconfirmation"] is False

        missing = await mcp_client.call_tool("place_order", {"confirmation_id": "missing"})
        assert missing.is_error is True

        placed = _tool_payload(
            await mcp_client.call_tool(
                "place_order",
                {"confirmation_id": preview["confirmation_id"]},
            )
        )
        assert placed["status"] == "PLACED"
        reused = await mcp_client.call_tool(
            "place_order",
            {"confirmation_id": preview["confirmation_id"]},
        )
        assert reused.is_error is True

        tracked = _tool_payload(
            await mcp_client.call_tool("track_order", {"order_id": placed["id"]})
        )
        assert tracked["id"] == placed["id"]
        cancelled = _tool_payload(
            await mcp_client.call_tool("cancel_order", {"order_id": placed["id"]})
        )
        assert cancelled["status"] == "CANCELLED"

    _run(_with_client(live_mcp, token, check))


def test_confirmation_ownership_and_reconfirm(live_mcp, live_base):
    owner = _eval_token(live_base, budget=300)
    stranger = _eval_token(live_base, budget=5000)

    async def owner_flow(mcp_client):
        await mcp_client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        preview = _tool_payload(await mcp_client.call_tool("preview_order", {}))
        assert preview["requires_reconfirmation"] is True
        assert preview["confirmation_id"] is None
        confirmed = _tool_payload(
            await mcp_client.call_tool("preview_order", {"reconfirm": True})
        )
        assert confirmed["confirmation_id"]
        return confirmed["confirmation_id"]

    confirmation_id = _run(_with_client(live_mcp, owner, owner_flow))

    async def stranger_flow(mcp_client):
        stolen = await mcp_client.call_tool(
            "place_order",
            {"confirmation_id": confirmation_id},
        )
        assert stolen.is_error is True

    _run(_with_client(live_mcp, stranger, stranger_flow))


def test_expired_confirmation_cannot_place_an_order(live_mcp, live_base, engine):
    from backend.app.models import OrderConfirmation

    token = _eval_token(live_base, budget=5000)

    async def preview(mcp_client):
        await mcp_client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        body = _tool_payload(await mcp_client.call_tool("preview_order", {}))
        return body["confirmation_id"]

    confirmation_id = _run(_with_client(live_mcp, token, preview))
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    try:
        confirmation = session.get(OrderConfirmation, confirmation_id)
        assert confirmation is not None
        confirmation.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        session.commit()
    finally:
        session.close()

    async def place(mcp_client):
        result = await mcp_client.call_tool(
            "place_order",
            {"confirmation_id": confirmation_id},
        )
        assert result.is_error is True

    _run(_with_client(live_mcp, token, place))


def test_stranger_cannot_track_or_cancel_another_users_order(live_mcp, live_base):
    owner = _eval_token(live_base, budget=5000)
    stranger = _eval_token(live_base, budget=5000)

    async def place(mcp_client):
        await mcp_client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        preview = _tool_payload(await mcp_client.call_tool("preview_order", {}))
        placed = _tool_payload(
            await mcp_client.call_tool(
                "place_order",
                {"confirmation_id": preview["confirmation_id"]},
            )
        )
        return placed["id"]

    order_id = _run(_with_client(live_mcp, owner, place))

    async def stranger_flow(mcp_client):
        tracked = await mcp_client.call_tool("track_order", {"order_id": order_id})
        cancelled = await mcp_client.call_tool("cancel_order", {"order_id": order_id})
        assert tracked.is_error is True
        assert cancelled.is_error is True

    _run(_with_client(live_mcp, stranger, stranger_flow))


def test_search_restaurants_tool(live_mcp, live_base):
    token = _eval_token(live_base)

    async def check(mcp_client):
        result = await mcp_client.call_tool("search_restaurants", {"cuisine": "South Indian"})
        assert result.is_error is False
        rows = _tool_payload(result)
        assert rows
        assert all(row["cuisine"] == "South Indian" for row in rows)

    _run(_with_client(live_mcp, token, check))


def test_get_menu_tool(live_mcp, live_base):
    token = _eval_token(live_base)

    async def check(mcp_client):
        result = await mcp_client.call_tool("get_menu", {"restaurant_id": "R001"})
        assert result.is_error is False
        dishes = _tool_payload(result)
        assert dishes[0]["id"] == "D0001"
        assert dishes[0]["restaurant_id"] == "R001"

    _run(_with_client(live_mcp, token, check))


def test_add_to_cart_tool(live_mcp, live_base):
    token = _eval_token(live_base)

    async def check(mcp_client):
        result = await mcp_client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        assert result.is_error is False
        cart = _tool_payload(result)
        assert cart["items"][0]["dish_id"] == "D0001"

    _run(_with_client(live_mcp, token, check))


def test_view_cart_tool(live_mcp, live_base):
    token = _eval_token(live_base)

    async def check(mcp_client):
        await mcp_client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        result = await mcp_client.call_tool("view_cart", {})
        assert result.is_error is False
        cart = _tool_payload(result)
        assert cart["total"] > 0

    _run(_with_client(live_mcp, token, check))


def test_preview_order_tool(live_mcp, live_base):
    token = _eval_token(live_base)

    async def check(mcp_client):
        await mcp_client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        result = await mcp_client.call_tool("preview_order", {})
        assert result.is_error is False
        preview = _tool_payload(result)
        assert preview["confirmation_id"]
        assert preview["restaurant_id"] == "R001"

    _run(_with_client(live_mcp, token, check))


def test_place_order_tool(live_mcp, live_base):
    token = _eval_token(live_base)

    async def check(mcp_client):
        await mcp_client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        preview = _tool_payload(await mcp_client.call_tool("preview_order", {}))
        result = await mcp_client.call_tool(
            "place_order",
            {"confirmation_id": preview["confirmation_id"]},
        )
        assert result.is_error is False
        order = _tool_payload(result)
        assert order["status"] == "PLACED"
        assert order["items"][0]["dish_id"] == "D0001"

    _run(_with_client(live_mcp, token, check))


def test_track_order_tool(live_mcp, live_base):
    token = _eval_token(live_base)

    async def check(mcp_client):
        await mcp_client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        preview = _tool_payload(await mcp_client.call_tool("preview_order", {}))
        placed = _tool_payload(
            await mcp_client.call_tool(
                "place_order",
                {"confirmation_id": preview["confirmation_id"]},
            )
        )
        result = await mcp_client.call_tool("track_order", {"order_id": placed["id"]})
        assert result.is_error is False
        tracked = _tool_payload(result)
        assert tracked["id"] == placed["id"]

    _run(_with_client(live_mcp, token, check))


def test_cancel_order_tool(live_mcp, live_base):
    token = _eval_token(live_base)

    async def check(mcp_client):
        await mcp_client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        preview = _tool_payload(await mcp_client.call_tool("preview_order", {}))
        placed = _tool_payload(
            await mcp_client.call_tool(
                "place_order",
                {"confirmation_id": preview["confirmation_id"]},
            )
        )
        result = await mcp_client.call_tool("cancel_order", {"order_id": placed["id"]})
        assert result.is_error is False
        cancelled = _tool_payload(result)
        assert cancelled["status"] == "CANCELLED"

    _run(_with_client(live_mcp, token, check))


def test_mcp_add_to_cart_invalidates_genie_confirmation(live_mcp, live_base):
    token = _eval_token(live_base)
    headers = {
        "Authorization": f"Bearer {token}",
        "Idempotency-Key": "mcp-cart-invalidate",
    }
    created = httpx.post(
        f"{live_base}/api/genie/chat",
        headers=headers,
        json={"message": "preview please"},
        timeout=10,
    )
    assert created.status_code == 200, created.text
    conversation_id = created.json()["conversation_id"]
    profile = httpx.get(f"{live_base}/api/profile", headers=headers, timeout=10)
    assert profile.status_code == 200
    app = _LIVE_APPS[live_base]
    store = app.state.genie_store
    with store.locked(conversation_id, profile.json()["user_id"]) as conversation:
        conversation.state = "awaiting_confirmation"
        conversation.confirmation_id = "conf-from-preview"
        conversation.last_preview = {"total": 240}

    async def check(mcp_client):
        result = await mcp_client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        assert result.is_error is False

    _run(_with_client(live_mcp, token, check))
    stored = store.snapshot(conversation_id)
    assert stored is not None
    assert stored.confirmation_id is None
    assert stored.last_preview is None
    assert stored.state == "collecting"


def test_mcp_app_exposes_the_commerce_database_dependency():
    app = create_app()
    assert app.state.mcp_server is not None
    assert get_db is not None
