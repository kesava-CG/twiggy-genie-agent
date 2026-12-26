"""Remove credentials and connection strings from log text."""

import re

from sqlalchemy.engine.url import make_url

_DATABASE_URL = re.compile(r"postgresql(?:\+[A-Za-z0-9_]+)?://[^\s'\"]+", re.IGNORECASE)
_ASSIGNMENT = re.compile(
    r"(?i)\b(jwt_secret|gemini_api_key|sarvam_api_key|database_url|test_database_url|postgres_password|password|secret)\b"
    r"\s*[:=]\s*([^\s,;]+)"
)
_BEARER = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")


def _configured_secrets() -> list[str]:
    """Return configured secret values for redaction. Never log these values."""
    try:
        from backend.app.config import ConfigurationError, get_settings

        settings = get_settings()
    except ConfigurationError:
        return []

    secrets = [settings.jwt_secret]
    if settings.gemini_api_key:
        secrets.append(settings.gemini_api_key)
    if settings.sarvam_api_key:
        secrets.append(settings.sarvam_api_key)
    for raw_url in (settings.database_url, settings.test_database_url):
        if not raw_url:
            continue
        secrets.append(raw_url)
        password = make_url(raw_url).password
        if password:
            secrets.append(password)
    return [value for value in secrets if value]


def redact(text: str) -> str:
    """Return text with database URLs, secrets and bearer tokens replaced."""
    cleaned = _DATABASE_URL.sub("[redacted-database-url]", text)
    cleaned = _ASSIGNMENT.sub(r"\1=[redacted]", cleaned)
    cleaned = _BEARER.sub(r"\1[redacted]", cleaned)
    cleaned = _JWT.sub("[redacted-jwt]", cleaned)
    for secret in sorted(_configured_secrets(), key=len, reverse=True):
        cleaned = cleaned.replace(secret, "[redacted-secret]")
    return cleaned
