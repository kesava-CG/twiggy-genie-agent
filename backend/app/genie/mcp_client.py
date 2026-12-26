"""Authenticated Streamable HTTP client for the existing Twiggy MCP server."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Self

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import (
    ConnectionClosedError,
    MCPError,
    RequestTimeoutError,
    SessionNotFoundError,
)
from mcp.types import CallToolResult, Tool
from starlette.types import ASGIApp

from backend.app.config import get_settings
from backend.app.genie.mcp_errors import (
    GenieMcpAuthError,
    GenieMcpConnectionError,
    GenieMcpError,
    GenieMcpProtocolError,
    GenieMcpTimeoutError,
)
from backend.app.redact import redact

logger = logging.getLogger("twiggy")

OFFICIAL_TOOLS = frozenset(
    {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    }
)
# Local MCP requests include the port because the development Host allowlist expects it.
MCP_ENDPOINT = "http://127.0.0.1:8000/mcp"
_AUTH_REQUIRED = "Authentication required"
_TIMEOUT = "MCP request timed out"
_CONNECTION = "MCP connection failed"
_PROTOCOL = "MCP protocol error"
_CLIENT_FAILURES = (
    BaseExceptionGroup,
    MCPError,
    httpx2.HTTPError,
    TimeoutError,
    OSError,
    RuntimeError,
)


@dataclass(frozen=True)
class GenieMcpTool:
    """One discovered MCP tool and its published schemas."""

    name: str
    description: str | None
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None


class GenieMcpClient:
    """One MCP session bound to one authenticated user JWT."""

    def __init__(
        self,
        token: str | None,
        *,
        app: ASGIApp | None = None,
        url: str | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        if app is None and url is None:
            raise ValueError("Provide the FastAPI app or an MCP URL")
        if app is not None and url is not None:
            raise ValueError("Provide either the FastAPI app or an MCP URL, not both")
        self._token = token.strip() if isinstance(token, str) else ""
        self._app = app
        self._url = url or MCP_ENDPOINT
        self._timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else get_settings().genie_mcp_timeout_seconds
        )
        self._sdk: Client | None = None
        self._http: httpx2.AsyncClient | None = None
        self._last_status: int | None = None
        self._session_id: str | None = None
        self._closed = False
        self.protocol_version: str | None = None
        self.server_name: str | None = None

    @property
    def connected(self) -> bool:
        return self._sdk is not None

    @property
    def http_closed(self) -> bool:
        return self._http is None or self._http.is_closed

    @property
    def transport_closed(self) -> bool:
        return self._sdk is None

    @property
    def session_id(self) -> str | None:
        return self._session_id

    async def __aenter__(self) -> Self:
        if not self._token:
            raise GenieMcpAuthError(_AUTH_REQUIRED)
        self._closed = False
        timeout = httpx2.Timeout(self._timeout_seconds)
        headers = {"Authorization": f"Bearer {self._token}"}
        transport = httpx2.ASGITransport(app=self._app) if self._app is not None else None
        self._http = httpx2.AsyncClient(
            transport=transport,
            headers=headers,
            timeout=timeout,
            event_hooks={"response": [self._capture_response]},
        )
        try:
            await self._http.__aenter__()
            streams = streamable_http_client(self._url, http_client=self._http)
            sdk = Client(
                streams,
                mode="legacy",
                read_timeout_seconds=self._timeout_seconds,
            )
            # Keep the SDK object before entering it so cancellation can still close it.
            self._sdk = sdk
            await sdk.__aenter__()
            self.protocol_version = sdk.protocol_version
            info = sdk.server_info
            self.server_name = None if info is None else info.name
            return self
        except BaseException as exc:
            if _is_cancellation(exc):
                await self._aclose_despite_cancel()
                raise
            if isinstance(exc, _CLIENT_FAILURES):
                mapped = self._map_error(exc)
                await self.aclose()
                raise mapped from None
            await self.aclose()
            raise

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._closed and self._sdk is None and self._http is None:
            return
        sdk = self._sdk
        http = self._http
        session_id = self._session_id
        url = self._url
        token = self._token
        self._sdk = None
        self.protocol_version = None
        self.server_name = None
        self._token = ""
        self._session_id = None
        self._closed = True
        cancelled: BaseException | None = None
        try:
            await self._close_sdk(sdk)
        except asyncio.CancelledError as exc:
            cancelled = exc
        except BaseExceptionGroup as exc:
            cancelled = self._cleanup_failure(exc, cancelled, "MCP client cleanup failed")
        except _CLIENT_FAILURES as exc:
            logger.error("MCP client cleanup failed: %s", redact(type(exc).__name__))
        try:
            await self._terminate_session(http, url, token, session_id)
        except asyncio.CancelledError as exc:
            cancelled = cancelled or exc
        except BaseExceptionGroup as exc:
            cancelled = self._cleanup_failure(exc, cancelled, "MCP session cleanup failed")
        except _CLIENT_FAILURES as exc:
            logger.error("MCP session cleanup failed: %s", redact(type(exc).__name__))
        try:
            await self._close_http(http)
        except asyncio.CancelledError as exc:
            cancelled = cancelled or exc
        except BaseExceptionGroup as exc:
            cancelled = self._cleanup_failure(exc, cancelled, "MCP HTTP cleanup failed")
        except _CLIENT_FAILURES as exc:
            logger.error("MCP HTTP cleanup failed: %s", redact(type(exc).__name__))
        finally:
            self._http = None
        if cancelled is not None:
            raise cancelled

    async def list_tools(self) -> list[GenieMcpTool]:
        client = self._require_client()
        try:
            listed = await client.list_tools()
        except _CLIENT_FAILURES as exc:
            raise self._map_error(exc) from None
        return [_tool_view(tool) for tool in listed.tools]

    async def call_tool(
        self,
        name: str,
        arguments: Mapping[str, Any] | None = None,
    ) -> CallToolResult:
        if name not in OFFICIAL_TOOLS:
            raise GenieMcpProtocolError("Unknown MCP tool")
        payload = dict(arguments or {})
        if "user_id" in payload:
            raise GenieMcpProtocolError("MCP tools do not accept user_id")
        client = self._require_client()
        try:
            result = await client.call_tool(name, payload)
        except _CLIENT_FAILURES as exc:
            raise self._map_error(exc) from None
        if result.is_error:
            raise GenieMcpProtocolError(_safe_tool_error(result))
        return result

    def _require_client(self) -> Client:
        if self._sdk is None:
            raise GenieMcpConnectionError("MCP client is not connected")
        return self._sdk

    async def _capture_response(self, response: httpx2.Response) -> None:
        self._last_status = response.status_code
        session_id = response.headers.get("mcp-session-id")
        if session_id:
            self._session_id = session_id

    async def _aclose_despite_cancel(self) -> None:
        cleanup = asyncio.create_task(self.aclose())
        try:
            await asyncio.shield(cleanup)
        except asyncio.CancelledError:
            try:
                await cleanup
            except _CLIENT_FAILURES as exc:
                logger.error("MCP client cleanup failed: %s", redact(type(exc).__name__))
        except _CLIENT_FAILURES as exc:
            logger.error("MCP client cleanup failed: %s", redact(type(exc).__name__))

    async def _close_sdk(self, sdk: Client | None) -> None:
        if sdk is None:
            return
        await sdk.__aexit__(None, None, None)

    async def _terminate_session(
        self,
        http: httpx2.AsyncClient | None,
        url: str,
        token: str,
        session_id: str | None,
    ) -> None:
        if http is None or http.is_closed or not session_id or not token:
            return
        await http.request(
            "DELETE",
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json, text/event-stream",
                "mcp-session-id": session_id,
            },
        )

    async def _close_http(self, http: httpx2.AsyncClient | None) -> None:
        if http is None or http.is_closed:
            return
        await http.aclose()

    def _cleanup_failure(
        self,
        exc: BaseException,
        cancelled: BaseException | None,
        message: str,
    ) -> BaseException | None:
        if _is_cancellation(exc):
            return cancelled or exc
        logger.error("%s: %s", message, redact(type(exc).__name__))
        return cancelled

    def _map_error(self, exc: BaseException) -> GenieMcpError:
        leaves = list(_iter_exceptions(exc))
        if self._last_status == 401 or any(_looks_unauthorized(item) for item in leaves):
            return GenieMcpAuthError(_AUTH_REQUIRED)
        connection_types = (
            ConnectionClosedError,
            SessionNotFoundError,
            httpx2.ConnectError,
            httpx2.ConnectTimeout,
            httpx2.NetworkError,
            httpx2.RemoteProtocolError,
        )
        if any(isinstance(item, connection_types) for item in leaves):
            return GenieMcpConnectionError(_CONNECTION)
        timeout_types = (TimeoutError, RequestTimeoutError, httpx2.TimeoutException)
        if any(isinstance(item, timeout_types) for item in leaves):
            return GenieMcpTimeoutError(_TIMEOUT)
        if any(isinstance(item, MCPError) for item in leaves):
            return GenieMcpProtocolError(_PROTOCOL)
        logger.error("MCP client failed: %s", redact(type(exc).__name__))
        return GenieMcpConnectionError(_CONNECTION)


def _tool_view(tool: Tool) -> GenieMcpTool:
    return GenieMcpTool(
        name=tool.name,
        description=tool.description,
        input_schema=dict(tool.input_schema or {}),
        output_schema=None if tool.output_schema is None else dict(tool.output_schema),
    )


def _safe_tool_error(result: CallToolResult) -> str:
    texts = [
        block.text
        for block in result.content
        if getattr(block, "text", None)
    ]
    detail = texts[0] if texts else _PROTOCOL
    cleaned = redact(detail).strip()
    return cleaned or _PROTOCOL


def _looks_unauthorized(exc: BaseException) -> bool:
    return isinstance(exc, httpx2.HTTPStatusError) and exc.response.status_code == 401


def _is_cancellation(exc: BaseException) -> bool:
    if isinstance(exc, asyncio.CancelledError):
        return True
    if isinstance(exc, BaseExceptionGroup):
        return bool(exc.exceptions) and all(_is_cancellation(item) for item in exc.exceptions)
    return False


def _iter_exceptions(exc: BaseException) -> list[BaseException]:
    found: list[BaseException] = []
    stack = [exc]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        marker = id(current)
        if marker in seen:
            continue
        seen.add(marker)
        found.append(current)
        if isinstance(current, BaseExceptionGroup):
            stack.extend(current.exceptions)
        if current.__cause__ is not None:
            stack.append(current.__cause__)
        if current.__context__ is not None:
            stack.append(current.__context__)
    return found
