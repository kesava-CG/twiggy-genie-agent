"""In-process calls from MCP tools to the Commerce API."""

from typing import Any

import httpx
from fastapi import FastAPI

_DESCRIPTION_KEYS = {"description"}


def strip_descriptions(value: Any) -> Any:
    """Remove untrusted description fields from Commerce API payloads."""
    if isinstance(value, dict):
        return {
            key: strip_descriptions(item)
            for key, item in value.items()
            if key not in _DESCRIPTION_KEYS
        }
    if isinstance(value, list):
        return [strip_descriptions(item) for item in value]
    return value


class CommerceApiError(Exception):
    """A Commerce API request failed. The message is safe to show to the caller."""

    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)


class CommerceClient:
    """Call the Commerce API in-process so its auth and database rules still run."""

    def __init__(self, app: FastAPI) -> None:
        self._app = app

    async def request(
        self,
        method: str,
        path: str,
        token: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> Any:
        transport = httpx.ASGITransport(app=self._app, raise_app_exceptions=False)
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://commerce.local",
        ) as client:
            response = await client.request(
                method,
                path,
                params=params,
                json=json,
                headers=headers,
            )
        if response.status_code >= 400:
            raise CommerceApiError(response.status_code, _safe_detail(response))
        if response.status_code == 204 or not response.content:
            return None
        return strip_descriptions(response.json())


def _safe_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return "Commerce API request failed"
    detail = payload.get("detail") if isinstance(payload, dict) else None
    if isinstance(detail, str) and detail:
        return detail
    return "Commerce API request failed"
