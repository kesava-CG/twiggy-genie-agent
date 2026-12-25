"""Verify Commerce API JWTs for every MCP request."""

import jwt
from mcp.server.auth.provider import AccessToken

from backend.app.config import get_settings
from backend.app.mcp_server.commerce import CommerceApiError, CommerceClient
from backend.app.security import JWT_ALGORITHM, read_access_token


class CommerceTokenVerifier:
    """Accept a bearer token only when the Commerce API accepts it."""

    def __init__(self, commerce: CommerceClient) -> None:
        self._commerce = commerce

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            user_id = read_access_token(token)
        except jwt.PyJWTError:
            return None
        try:
            profile = await self._commerce.request("GET", "/api/profile", token)
        except CommerceApiError:
            return None
        if not isinstance(profile, dict) or profile.get("user_id") != user_id:
            return None
        return AccessToken(
            token=token,
            client_id=user_id,
            subject=user_id,
            scopes=[],
            expires_at=_expires_at(token),
        )


def _expires_at(token: str) -> int | None:
    try:
        payload = jwt.decode(
            token,
            get_settings().jwt_secret,
            algorithms=[JWT_ALGORITHM],
            options={"require": ["exp", "sub"]},
        )
    except jwt.PyJWTError:
        return None
    expires = payload.get("exp")
    if isinstance(expires, (int, float)):
        return int(expires)
    return None
