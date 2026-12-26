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


def _production_env(monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PUBLIC_ORIGIN", "https://twiggy.example")
    monkeypatch.setenv("GENIE_LLM_PROVIDER", "sarvam")
    monkeypatch.setenv("SARVAM_API_KEY", "test-only-sarvam-api-key-not-for-production")
    monkeypatch.setenv("SARVAM_MODEL", "sarvam-105b")


def test_local_settings_keep_forwarded_ip_default(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)
    settings = Settings(_env_file=None)
    assert settings.app_env == "development"
    assert settings.forwarded_allow_ips == "127.0.0.1"
    assert settings.trust_proxy_headers is False


def test_production_accepts_proxy_ips_and_cidrs(monkeypatch):
    _production_env(monkeypatch)
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "127.0.0.1, 10.0.0.0/8, ::1")
    settings = Settings(_env_file=None)
    assert settings.forwarded_allow_ips == "127.0.0.1,10.0.0.0/8,::1"


def test_production_rejects_wildcard_and_non_proxy_forwarded_ips(monkeypatch):
    _production_env(monkeypatch)
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "*")
    with pytest.raises(ValidationError, match="FORWARDED_ALLOW_IPS"):
        Settings(_env_file=None)

    _production_env(monkeypatch)
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "proxy.internal")
    with pytest.raises(ValidationError, match="FORWARDED_ALLOW_IPS"):
        Settings(_env_file=None)


def test_local_settings_keep_localhost_mcp_defaults(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("PUBLIC_ORIGIN", raising=False)
    monkeypatch.delenv("MCP_ALLOWED_HOSTS", raising=False)
    settings = Settings(_env_file=None)
    assert settings.app_env == "development"
    assert settings.public_origin == "http://127.0.0.1:8000"
    assert settings.resolved_mcp_issuer_url == "http://127.0.0.1:8000"
    assert settings.resolved_mcp_resource_server_url == "http://127.0.0.1:8000/mcp"
    assert "127.0.0.1:*" in settings.mcp_allowed_host_list
    assert settings.trust_proxy_headers is False


def test_production_settings_require_explicit_sarvam(monkeypatch):
    _production_env(monkeypatch)
    settings = Settings(_env_file=None)
    assert settings.genie_llm_provider == "sarvam"
    assert settings.resolved_mcp_issuer_url == "https://twiggy.example"
    assert settings.resolved_mcp_resource_server_url == "https://twiggy.example/mcp"
    assert "twiggy.example" in settings.mcp_allowed_host_list

    monkeypatch.delenv("GENIE_LLM_PROVIDER", raising=False)
    with pytest.raises(ValidationError, match="GENIE_LLM_PROVIDER=sarvam"):
        Settings(_env_file=None)

    monkeypatch.setenv("GENIE_LLM_PROVIDER", "gemini")
    with pytest.raises(ValidationError, match="GENIE_LLM_PROVIDER=sarvam"):
        Settings(_env_file=None)


def test_production_settings_reject_http_origin_and_missing_sarvam_key(monkeypatch):
    _production_env(monkeypatch)
    monkeypatch.setenv("PUBLIC_ORIGIN", "http://twiggy.example")
    with pytest.raises(ValidationError, match="https"):
        Settings(_env_file=None)

    _production_env(monkeypatch)
    monkeypatch.setenv("SARVAM_API_KEY", "<sarvam-api-key>")
    with pytest.raises(ValidationError, match="SARVAM_API_KEY"):
        Settings(_env_file=None)


def test_production_settings_error_omits_secrets(monkeypatch):
    _production_env(monkeypatch)
    monkeypatch.setenv("GENIE_LLM_PROVIDER", "")
    with pytest.raises(ConfigurationError) as caught:
        get_settings()
    message = str(caught.value)
    assert "test-only-sarvam-api-key-not-for-production" not in message
    assert TEST_JWT_SECRET not in message
    assert "postgresql" not in message


def test_settings_reject_unknown_llm_provider(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("GENIE_LLM_PROVIDER", "unknown")
    with pytest.raises(ConfigurationError) as caught:
        get_settings()
    assert "genie_llm_provider" in str(caught.value)
