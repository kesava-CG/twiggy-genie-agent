import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from backend.app.config import ConfigurationError, get_settings
from backend.app.main import create_app
from scripts import start_server
from scripts.start_server import require_single_worker
from tests.conftest import TEST_JWT_SECRET

TEST_DATABASE_URL = "postgresql+psycopg://twiggy:test-only-db-password@localhost:5432/twiggy_test"


def _production_env(monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PUBLIC_ORIGIN", "https://twiggy.example")
    monkeypatch.setenv("GENIE_LLM_PROVIDER", "sarvam")
    monkeypatch.setenv("SARVAM_API_KEY", "test-only-sarvam-api-key-not-for-production")
    monkeypatch.setenv("SARVAM_MODEL", "sarvam-105b")
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "127.0.0.1")


def test_production_app_starts_and_rejects_an_unknown_host(monkeypatch):
    _production_env(monkeypatch)
    app = create_app()
    with TestClient(app, base_url="https://twiggy.example") as allowed:
        accepted = allowed.get("/health")
        assert accepted.status_code == 200
        assert accepted.json() == {"status": "ok"}

    rejected_app = create_app()
    with TestClient(rejected_app, base_url="https://evil.example") as rejected:
        denied = rejected.get("/health")
        assert denied.status_code == 400
        assert "Invalid host header" in denied.text

    forged_app = create_app()
    with TestClient(forged_app, base_url="https://evil.example") as forged:
        spoofed = forged.get(
            "/health",
            headers={
                "X-Forwarded-Host": "twiggy.example",
                "X-Forwarded-Proto": "https",
                "X-Forwarded-For": "203.0.113.10",
            },
        )
        assert spoofed.status_code == 400
        assert "Invalid host header" in spoofed.text


def test_mcp_rejects_an_invalid_host(client):
    registered = client.post(
        "/api/auth/register",
        json={
            "email": "mcp-host@example.com",
            "password": "correct-horse",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 5000,
        },
    )
    assert registered.status_code == 200, registered.text
    token = registered.json()["token"]

    async def call():
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://evil.example:8000",
        ) as http:
            return await http.post(
                "/mcp",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                },
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )

    response = asyncio.run(call())
    assert response.status_code == 421


def test_forged_forwarded_headers_are_ignored_from_an_untrusted_client():
    seen: dict[str, object] = {}

    async def app(scope, receive, send):
        seen["scheme"] = scope["scheme"]
        seen["client"] = scope["client"]
        seen["host"] = dict(scope["headers"]).get(b"host")
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = ProxyHeadersMiddleware(app, trusted_hosts="127.0.0.1")

    async def call(client_host: str) -> None:
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/health",
            "raw_path": b"/health",
            "query_string": b"",
            "headers": [
                (b"host", b"twiggy.example"),
                (b"x-forwarded-proto", b"https"),
                (b"x-forwarded-for", b"203.0.113.10"),
                (b"x-forwarded-host", b"evil.example"),
            ],
            "client": (client_host, 50000),
            "server": ("127.0.0.1", 8000),
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            return None

        await middleware(scope, receive, send)

    asyncio.run(call("testclient"))
    assert seen["scheme"] == "http"
    assert seen["client"] == ("testclient", 50000)
    assert seen["host"] == b"twiggy.example"

    asyncio.run(call("127.0.0.1"))
    assert seen["scheme"] == "https"
    assert seen["client"][0] == "203.0.113.10"
    assert seen["host"] == b"twiggy.example"


def test_production_startup_rejects_wildcard_forwarded_ips(monkeypatch):
    _production_env(monkeypatch)
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "*")
    with pytest.raises(ConfigurationError, match="forwarded_allow_ips"):
        get_settings()
    with pytest.raises(ConfigurationError, match="forwarded_allow_ips"):
        create_app()


def test_trusted_proxy_configuration_accepts_forwarded_scheme_only_from_that_proxy():
    seen: dict[str, object] = {}

    async def app(scope, receive, send):
        seen["scheme"] = scope["scheme"]
        seen["client"] = scope["client"]
        seen["host"] = dict(scope["headers"]).get(b"host")
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = ProxyHeadersMiddleware(app, trusted_hosts="10.0.0.0/8")

    async def call(client_host: str) -> None:
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/health",
            "raw_path": b"/health",
            "query_string": b"",
            "headers": [
                (b"host", b"twiggy.example"),
                (b"x-forwarded-proto", b"https"),
                (b"x-forwarded-for", b"203.0.113.10"),
                (b"x-forwarded-host", b"evil.example"),
            ],
            "client": (client_host, 50000),
            "server": ("127.0.0.1", 8000),
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            return None

        await middleware(scope, receive, send)

    asyncio.run(call("203.0.113.10"))
    assert seen["scheme"] == "http"
    assert seen["host"] == b"twiggy.example"

    asyncio.run(call("10.1.2.3"))
    assert seen["scheme"] == "https"
    assert seen["client"][0] == "203.0.113.10"
    assert seen["host"] == b"twiggy.example"


def test_start_server_is_the_one_worker_production_command(monkeypatch):
    captured: dict[str, object] = {}

    def fake_run(*args, **kwargs):
        captured["args"] = args
        captured.update(kwargs)

    monkeypatch.setattr(start_server.uvicorn, "run", fake_run)
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    monkeypatch.delenv("UVICORN_WORKERS", raising=False)
    start_server.main()
    assert captured["workers"] == 1
    assert captured["args"] == ("backend.app.main:app",)


def test_start_server_rejects_multiple_workers(monkeypatch):
    monkeypatch.setenv("WEB_CONCURRENCY", "2")
    try:
        require_single_worker()
    except SystemExit as exc:
        assert "exactly one worker" in str(exc)
    else:
        raise AssertionError("multiple workers were accepted")
    monkeypatch.setenv("WEB_CONCURRENCY", "1")
    require_single_worker()
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    monkeypatch.setenv("UVICORN_WORKERS", "2")
    try:
        require_single_worker()
    except SystemExit as exc:
        assert "exactly one worker" in str(exc)
    else:
        raise AssertionError("multiple workers were accepted")
