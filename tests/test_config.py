import pytest
from pydantic import ValidationError

from backend.app.config import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_GENIE_LLM_PROVIDER,
    DEFAULT_SARVAM_MODEL,
    PROJECT_ROOT,
    ConfigurationError,
    Settings,
    get_settings,
)
from tests.conftest import TEST_JWT_SECRET

TEST_DATABASE_URL = "postgresql+psycopg://twiggy:test-only-db-password@localhost:5432/twiggy"


def test_settings_read_database_url_from_environment(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("DATASET_DIR", "")
    settings = Settings(_env_file=None)
    assert settings.database_url.startswith("postgresql+psycopg://")
    assert settings.dataset_dir == PROJECT_ROOT / "twiggy_genie_v1"
    assert settings.genie_conversation_ttl_minutes == 30
    assert settings.genie_max_history_messages == 20
    assert settings.genie_idempotency_ttl_minutes == 30
    assert settings.genie_max_idempotency_records == 1000
    assert settings.genie_mcp_timeout_seconds == 10
    assert settings.genie_llm_timeout_seconds == 60
    assert settings.genie_llm_max_context_chars == 12000
    assert settings.genie_llm_max_output_chars == 4000


def test_settings_require_database_url(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    with pytest.raises(ValidationError, match="database_url"):
        Settings(_env_file=None)


def test_settings_reject_missing_empty_and_weak_jwt_secrets(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.delenv("JWT_SECRET", raising=False)
    with pytest.raises(ValidationError, match="jwt_secret"):
        Settings(_env_file=None)

    monkeypatch.setenv("JWT_SECRET", "")
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        Settings(_env_file=None)

    monkeypatch.setenv("JWT_SECRET", "short-secret")
    with pytest.raises(ValidationError, match="at least 32"):
        Settings(_env_file=None)

    monkeypatch.setenv("JWT_SECRET", "passwordpasswordpasswordpassword")
    with pytest.raises(ValidationError, match="too weak"):
        Settings(_env_file=None)

    monkeypatch.setenv("JWT_SECRET", "changeme")
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        Settings(_env_file=None)

    monkeypatch.setenv("JWT_SECRET", "weak-jwt-secret-not-for-real-use")
    with pytest.raises(ValidationError, match="too weak"):
        Settings(_env_file=None)


def test_settings_accept_the_separate_test_secret(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    settings = Settings(_env_file=None)
    assert settings.jwt_secret == TEST_JWT_SECRET
    assert len(settings.jwt_secret) >= 32


def test_get_settings_error_omits_secret_and_database_url(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", "short-secret")
    with pytest.raises(ConfigurationError, match="jwt_secret") as caught:
        get_settings()
    message = str(caught.value)
    assert "short-secret" not in message
    assert "postgresql" not in message
    assert "test-only-db-password" not in message


def test_settings_default_gemini_model_when_unset(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    settings = Settings(_env_file=None)
    assert settings.gemini_api_key is None
    assert settings.gemini_model == DEFAULT_GEMINI_MODEL
    assert settings.gemini_model == "gemini-4-hydrogen"


def test_settings_read_gemini_timeout_from_environment(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("GENIE_LLM_TIMEOUT_SECONDS", "45")
    settings = Settings(_env_file=None)
    assert settings.genie_llm_timeout_seconds == 45
    assert settings.gemini_model == "gemini-4-hydrogen"


def test_settings_reject_non_positive_gemini_timeout(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("GENIE_LLM_TIMEOUT_SECONDS", "0")
    with pytest.raises(ConfigurationError) as caught:
        get_settings()
    assert "genie_llm_timeout_seconds" in str(caught.value)


def test_settings_read_gemini_key_and_model_from_environment(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("GEMINI_API_KEY", "test-only-gemini-api-key-not-for-production")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-helium")
    settings = Settings(_env_file=None)
    assert settings.gemini_api_key == "test-only-gemini-api-key-not-for-production"
    assert settings.gemini_model == "gemini-helium"


def test_settings_treat_blank_and_placeholder_gemini_keys_as_unset(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("GEMINI_MODEL", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    settings = Settings(_env_file=None)
    assert settings.gemini_api_key is None
    assert settings.gemini_model == DEFAULT_GEMINI_MODEL

    monkeypatch.setenv("GEMINI_API_KEY", "<gemini-api-key>")
    settings = Settings(_env_file=None)
    assert settings.gemini_api_key is None


def test_get_settings_error_omits_gemini_api_key(monkeypatch):
    leaked = "test-only-gemini-api-key-not-for-production"
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", "short-secret")
    monkeypatch.setenv("GEMINI_API_KEY", leaked)
    monkeypatch.setenv("GEMINI_MODEL", "   ")
    with pytest.raises(ConfigurationError) as caught:
        get_settings()
    message = str(caught.value)
    assert leaked not in message
    assert "short-secret" not in message
    assert "jwt_secret" in message or "gemini_model" in message


def test_settings_default_sarvam_model_and_gemini_provider(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    monkeypatch.delenv("SARVAM_MODEL", raising=False)
    monkeypatch.delenv("GENIE_LLM_PROVIDER", raising=False)
    settings = Settings(_env_file=None)
    assert settings.sarvam_api_key is None
    assert settings.sarvam_model == DEFAULT_SARVAM_MODEL
    assert settings.genie_llm_provider == DEFAULT_GENIE_LLM_PROVIDER


def test_settings_read_sarvam_key_model_and_provider(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("SARVAM_API_KEY", "test-only-sarvam-api-key-not-for-production")
    monkeypatch.setenv("SARVAM_MODEL", "sarvam-105b")
    monkeypatch.setenv("GENIE_LLM_PROVIDER", "sarvam")
    settings = Settings(_env_file=None)
    assert settings.sarvam_api_key == "test-only-sarvam-api-key-not-for-production"
    assert settings.sarvam_model == "sarvam-105b"
    assert settings.genie_llm_provider == "sarvam"


def test_settings_treat_blank_and_placeholder_sarvam_keys_as_unset(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("SARVAM_API_KEY", "")
    monkeypatch.setenv("SARVAM_MODEL", "")
    settings = Settings(_env_file=None)
    assert settings.sarvam_api_key is None
    assert settings.sarvam_model == DEFAULT_SARVAM_MODEL

    monkeypatch.setenv("SARVAM_API_KEY", "<sarvam-api-key>")
    settings = Settings(_env_file=None)
    assert settings.sarvam_api_key is None


def test_settings_reject_unknown_llm_provider(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("GENIE_LLM_PROVIDER", "unknown")
    with pytest.raises(ConfigurationError) as caught:
        get_settings()
    assert "genie_llm_provider" in str(caught.value)
