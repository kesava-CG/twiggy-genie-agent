import asyncio
import socket
from datetime import UTC, datetime, timedelta

import httpx2
import jwt
import pytest

from backend.app.deps import get_db
from backend.app.genie.mcp_client import OFFICIAL_TOOLS, GenieMcpClient
from backend.app.genie.mcp_errors import (
    GenieMcpAuthError,
    GenieMcpConnectionError,
    GenieMcpProtocolError,
    GenieMcpTimeoutError,
)
from backend.app.redact import redact
from tests.conftest import TEST_JWT_SECRET

MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}


def _require_test_app(app):
    if get_db not in getattr(app, "dependency_overrides", {}):
        raise AssertionError("M4.3 tests must use the guarded twiggy_test get_db override")
    return app


def _pending_tasks(before: set[asyncio.Task]) -> list[asyncio.Task]:
    current = asyncio.current_task()
    leftover = []
    for task in asyncio.all_tasks():
        if task is current or task in before or task.done():
            continue
        coro = task.get_coro()
        module = getattr(coro, "__module__", "") or ""
        qualname = getattr(coro, "__qualname__", "")
        # Starlette starts one process-level SSE shutdown watcher after the first
        # server SSE response. It belongs to the test app, not the Genie client.
        if module.startswith("sse_starlette") or qualname.endswith("_shutdown_watcher"):
            continue
        leftover.append(task)
    return leftover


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
    return response.json()["token"]


def _run(coro):
    return asyncio.run(coro)


def _closed_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


async def _hanging_mcp(scope, receive, send):
    if scope["type"] != "http":
        return
    await asyncio.sleep(2)
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"late"})


class _HangAfterInitialize:
    """Let initialize finish, then stall later MCP traffic except session DELETE."""

    def __init__(self, app):
        self.app = app
        self.initialize_finished = asyncio.Event()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path") != "/mcp":
            await self.app(scope, receive, send)
            return
        if scope.get("method") == "DELETE" or not self.initialize_finished.is_set():
            saw_session = False

            async def send_wrapper(message):
                nonlocal saw_session
                if message["type"] == "http.response.start":
                    headers = {
                        key.decode("latin1").lower(): value.decode("latin1")
                        for key, value in message.get("headers", [])
                    }
                    if headers.get("mcp-session-id"):
                        saw_session = True
                await send(message)

            await self.app(scope, receive, send_wrapper)
            if saw_session:
                self.initialize_finished.set()
            return
        await asyncio.sleep(30)


async def _cancel_initialization(mcp_client: GenieMcpClient, ready: asyncio.Event) -> None:
    before = set(asyncio.all_tasks())
    task = asyncio.create_task(mcp_client.__aenter__())
    await ready.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert mcp_client.connected is False
    assert mcp_client.http_closed is True
    assert mcp_client.transport_closed is True
    assert mcp_client.session_id is None
    await mcp_client.aclose()
    assert mcp_client.http_closed is True
    assert _pending_tasks(before) == []


def test_genie_mcp_client_connects_and_initializes(client):
    token = _register(client, "mcp-client-connect@example.com")
    app = _require_test_app(client.app)

    async def check():
        async with GenieMcpClient(token, app=app) as mcp_client:
            assert mcp_client.connected is True
            assert mcp_client.protocol_version
            assert mcp_client.server_name == "twiggy"
            assert mcp_client.session_id
            assert mcp_client.http_closed is False

    _run(check())


def test_genie_mcp_client_discovers_exactly_eight_tools_and_schemas(client):
    token = _register(client, "mcp-client-tools@example.com")

    async def check():
        async with GenieMcpClient(token, app=_require_test_app(client.app)) as mcp_client:
            tools = await mcp_client.list_tools()
        names = {tool.name for tool in tools}
        assert names == OFFICIAL_TOOLS
        assert len(tools) == 8
        for tool in tools:
            assert tool.input_schema
            assert tool.input_schema.get("type") == "object"
            properties = tool.input_schema.get("properties") or {}
            assert "user_id" not in properties
            assert tool.output_schema is not None

    _run(check())


def test_genie_mcp_client_rejects_missing_jwt(client):
    async def check():
        with pytest.raises(GenieMcpAuthError, match="Authentication required"):
            async with GenieMcpClient(None, app=_require_test_app(client.app)):
                pass
        with pytest.raises(GenieMcpAuthError, match="Authentication required"):
            async with GenieMcpClient("   ", app=_require_test_app(client.app)):
                pass

    _run(check())


def test_genie_mcp_client_rejects_invalid_jwt(client):
    async def check():
        mcp_client = GenieMcpClient("not-a-token", app=_require_test_app(client.app))
        with pytest.raises(GenieMcpAuthError, match="Authentication required") as caught:
            async with mcp_client:
                pass
        assert "not-a-token" not in str(caught.value)
        assert mcp_client.connected is False
        assert mcp_client.http_closed is True

    _run(check())


def test_genie_mcp_client_rejects_expired_jwt(client):
    expired = jwt.encode(
        {"sub": "missing-user", "exp": datetime.now(UTC) - timedelta(minutes=1)},
        TEST_JWT_SECRET,
        algorithm="HS256",
    )

    async def check():
        mcp_client = GenieMcpClient(expired, app=_require_test_app(client.app))
        with pytest.raises(GenieMcpAuthError, match="Authentication required") as caught:
            async with mcp_client:
                pass
        assert expired not in str(caught.value)
        assert mcp_client.http_closed is True

    _run(check())


def test_genie_mcp_client_isolates_two_users(client):
    owner = _register(client, "mcp-client-owner@example.com")
    stranger = _register(client, "mcp-client-stranger@example.com")
    added = client.post(
        "/api/cart/items",
        headers={"Authorization": f"Bearer {owner}"},
        json={"dish_id": "D0001", "quantity": 1},
    )
    assert added.status_code == 200

    async def check():
        async with GenieMcpClient(owner, app=_require_test_app(client.app)) as owner_client:
            owner_cart = await owner_client.call_tool("view_cart", {})
            owner_session = owner_client.session_id
        async with GenieMcpClient(stranger, app=_require_test_app(client.app)) as stranger_client:
            stranger_cart = await stranger_client.call_tool("view_cart", {})
            stranger_session = stranger_client.session_id
        owner_items = owner_cart.structured_content["items"]
        stranger_items = stranger_cart.structured_content["items"]
        assert [item["dish_id"] for item in owner_items] == ["D0001"]
        assert stranger_items == []
        assert owner_session
        assert stranger_session
        assert owner_session != stranger_session

    _run(check())


def test_genie_mcp_client_concurrent_users_do_not_share_auth(client):
    first = _register(client, "mcp-client-concurrent-a@example.com")
    second = _register(client, "mcp-client-concurrent-b@example.com")
    client.post(
        "/api/cart/items",
        headers={"Authorization": f"Bearer {first}"},
        json={"dish_id": "D0001", "quantity": 2},
    )
    client.post(
        "/api/cart/items",
        headers={"Authorization": f"Bearer {second}"},
        json={"dish_id": "D0005", "quantity": 1},
    )

    async def view(token: str) -> tuple[str | None, list[str]]:
        async with GenieMcpClient(token, app=_require_test_app(client.app)) as mcp_client:
            cart = await mcp_client.call_tool("view_cart", {})
            dishes = [item["dish_id"] for item in cart.structured_content["items"]]
            return mcp_client.session_id, dishes

    async def check():
        first_result, second_result = await asyncio.gather(view(first), view(second))
        assert first_result[0] != second_result[0]
        assert first_result[1] == ["D0001"]
        assert second_result[1] == ["D0005"]

    _run(check())


def test_genie_mcp_client_closes_http_and_session(client):
    token = _register(client, "mcp-client-cleanup@example.com")

    async def check():
        mcp_client = GenieMcpClient(token, app=_require_test_app(client.app))
        async with mcp_client:
            session_id = mcp_client.session_id
            assert session_id
            assert mcp_client.http_closed is False
        assert mcp_client.connected is False
        assert mcp_client.http_closed is True
        reused = client.post(
            "/mcp",
            headers={
                **MCP_HEADERS,
                "Authorization": f"Bearer {token}",
                "mcp-session-id": session_id,
            },
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        )
        assert reused.status_code == 404

    _run(check())


def test_genie_mcp_client_connection_refusal():
    port = _closed_port()

    async def check():
        mcp_client = GenieMcpClient(
            "connection-test-token",
            url=f"http://127.0.0.1:{port}/mcp",
            timeout_seconds=1,
        )
        with pytest.raises(GenieMcpConnectionError, match="MCP connection failed"):
            async with mcp_client:
                pass
        assert mcp_client.http_closed is True

    _run(check())


def test_genie_mcp_client_timeout():
    async def check():
        mcp_client = GenieMcpClient(
            "timeout-test-token",
            app=_hanging_mcp,
            timeout_seconds=0.2,
        )
        with pytest.raises(GenieMcpTimeoutError, match="MCP request timed out"):
            async with mcp_client:
                pass
        assert mcp_client.http_closed is True

    _run(check())


def test_genie_mcp_client_cleans_up_after_failed_initialization(client):
    async def check():
        mcp_client = GenieMcpClient("not-a-token", app=_require_test_app(client.app))
        with pytest.raises(GenieMcpAuthError):
            async with mcp_client:
                pass
        assert mcp_client.connected is False
        assert mcp_client.http_closed is True
        assert mcp_client.session_id is None

    _run(check())


def test_genie_mcp_client_redacts_sensitive_errors(client, caplog):
    token = _register(client, "mcp-client-redact@example.com")

    async def check():
        mcp_client = GenieMcpClient(token, app=_require_test_app(client.app))
        with pytest.raises(GenieMcpAuthError) as caught:
            async with GenieMcpClient(f"{token}-tampered", app=_require_test_app(client.app)):
                pass
        message = str(caught.value)
        assert token not in message
        assert "Bearer" not in message
        assert token not in redact(f"Authorization: Bearer {token}")
        assert mcp_client.connected is False

    with caplog.at_level("ERROR"):
        _run(check())
    combined = " ".join(record.getMessage() for record in caplog.records)
    assert token not in combined
    assert f"Bearer {token}" not in combined


def test_genie_mcp_client_rejects_user_id_argument(client):
    token = _register(client, "mcp-client-userid@example.com")

    async def check():
        async with GenieMcpClient(token, app=_require_test_app(client.app)) as mcp_client:
            with pytest.raises(GenieMcpProtocolError, match="user_id"):
                await mcp_client.call_tool("view_cart", {"user_id": "someone-else"})

    _run(check())


def test_genie_mcp_client_cancels_after_http_client_creation(monkeypatch):
    created = asyncio.Event()
    real_aenter = httpx2.AsyncClient.__aenter__

    async def pause_after_create(self):
        result = await real_aenter(self)
        created.set()
        await asyncio.Future()
        return result

    monkeypatch.setattr(httpx2.AsyncClient, "__aenter__", pause_after_create)

    async def check():
        mcp_client = GenieMcpClient(
            "cancel-http-token",
            app=_hanging_mcp,
            timeout_seconds=5,
        )
        await _cancel_initialization(mcp_client, created)

    _run(check())


def test_genie_mcp_client_cancels_while_streamable_http_initialization_is_pending():
    started = asyncio.Event()

    async def hanging(scope, receive, send):
        if scope["type"] != "http":
            return
        started.set()
        await asyncio.sleep(30)

    async def check():
        mcp_client = GenieMcpClient(
            "cancel-stream-token",
            app=hanging,
            timeout_seconds=5,
        )
        await _cancel_initialization(mcp_client, started)

    _run(check())


def test_genie_mcp_client_cancels_after_partial_session_initialization(client):
    token = _register(client, "mcp-client-cancel-partial@example.com")
    wrapped = _HangAfterInitialize(_require_test_app(client.app))

    async def check():
        mcp_client = GenieMcpClient(token, app=wrapped, timeout_seconds=5)
        before = set(asyncio.all_tasks())
        task = asyncio.create_task(mcp_client.__aenter__())
        await wrapped.initialize_finished.wait()
        session_id = mcp_client.session_id
        assert session_id
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert mcp_client.connected is False
        assert mcp_client.http_closed is True
        assert mcp_client.transport_closed is True
        assert mcp_client.session_id is None
        await mcp_client.aclose()
        reused = client.post(
            "/mcp",
            headers={
                **MCP_HEADERS,
                "Authorization": f"Bearer {token}",
                "Host": "127.0.0.1:8000",
                "mcp-session-id": session_id,
            },
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        )
        assert reused.status_code == 404
        assert _pending_tasks(before) == []

    _run(check())


def test_unrelated_401_text_is_not_classified_as_authentication_failure():
    mcp_client = GenieMcpClient("classify-token", url="http://127.0.0.1:9/mcp")
    mapped = mcp_client._map_error(RuntimeError("catalogue row 401 is unavailable"))
    assert isinstance(mapped, GenieMcpConnectionError)
    assert not isinstance(mapped, GenieMcpAuthError)
    assert "401" not in str(mapped)


def test_m43_probe_guard_rejects_an_unoverridden_app():
    class BareApp:
        def __init__(self) -> None:
            self.dependency_overrides = {}

    with pytest.raises(AssertionError, match="twiggy_test"):
        _require_test_app(BareApp())
