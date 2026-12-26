import io
import logging

from backend.app.config import get_settings
from backend.app.main import _RedactingFilter
from backend.app.redact import redact


def _formatted_exception_log(message: str, error: Exception) -> str:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    handler.addFilter(_RedactingFilter())
    logger = logging.getLogger("twiggy-redaction-test")
    logger.handlers = [handler]
    logger.setLevel(logging.ERROR)
    logger.propagate = False
    try:
        raise error
    except Exception:
        logger.exception(message)
    return stream.getvalue()


def test_exception_traceback_redacts_database_url_password_secret_and_bearer():
    settings = get_settings()
    password = "local-db-password-value"
    database_url = f"postgresql+psycopg://twiggy:{password}@localhost:5432/twiggy"
    jwt_secret = settings.jwt_secret
    bearer = "Bearer abc.def.ghi-token"
    error = RuntimeError(
        f"failed {database_url} password={password} jwt_secret={jwt_secret} {bearer}"
    )

    output = _formatted_exception_log("order lookup failed", error)

    assert "RuntimeError" in output
    assert "order lookup failed" in output
    assert "Traceback" in output
    assert database_url not in output
    assert password not in output
    assert jwt_secret not in output
    assert "abc.def.ghi-token" not in output
    assert "[redacted-" in output


def test_redact_keeps_non_sensitive_debug_text():
    text = "cart lock failed for user 123"
    assert redact(text) == text


def test_redact_removes_gemini_api_key(monkeypatch):
    gemini_key = "test-only-gemini-api-key-not-for-production"
    monkeypatch.setenv("GEMINI_API_KEY", gemini_key)
    assignment = redact(f"GEMINI_API_KEY={gemini_key}")
    bare = redact(f"provider failed for {gemini_key}")
    assert gemini_key not in assignment
    assert gemini_key not in bare
    assert "GEMINI_API_KEY=[redacted]" in assignment
    assert "[redacted-secret]" in bare


def test_redact_removes_sarvam_api_key(monkeypatch):
    sarvam_key = "test-only-sarvam-api-key-not-for-production"
    monkeypatch.setenv("SARVAM_API_KEY", sarvam_key)
    assignment = redact(f"SARVAM_API_KEY={sarvam_key}")
    bare = redact(f"provider failed for {sarvam_key}")
    assert sarvam_key not in assignment
    assert sarvam_key not in bare
    assert "SARVAM_API_KEY=[redacted]" in assignment
    assert "[redacted-secret]" in bare
