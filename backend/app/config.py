"""Application settings loaded from environment variables."""

from pathlib import Path

from pydantic import ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MIN_JWT_SECRET_LENGTH = 32
DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"
DEFAULT_SARVAM_MODEL = "sarvam-105b"
DEFAULT_GENIE_LLM_PROVIDER = "gemini"
_GENIE_LLM_PROVIDERS = frozenset({"gemini", "sarvam"})
_GEMINI_KEY_PLACEHOLDERS = {
    "<gemini-api-key>",
    "gemini-api-key",
    "your-api-key",
    "changeme",
}
_SARVAM_KEY_PLACEHOLDERS = {
    "<sarvam-api-key>",
    "sarvam-api-key",
    "your-api-key",
    "changeme",
}


def usable_gemini_api_key(value: str | None) -> str | None:
    """Return a usable Gemini API key, or None for blank and placeholder values."""
    if not isinstance(value, str):
        return None
    key = value.strip()
    if not key or key.lower() in _GEMINI_KEY_PLACEHOLDERS:
        return None
    return key


def usable_sarvam_api_key(value: str | None) -> str | None:
    """Return a usable Sarvam API key, or None for blank and placeholder values."""
    if not isinstance(value, str):
        return None
    key = value.strip()
    if not key or key.lower() in _SARVAM_KEY_PLACEHOLDERS:
        return None
    return key


_WEAK_JWT_SECRETS = {
    "changeme",
    "jwt_secret",
    "password",
    "secret",
    "secret123",
    "twiggy",
    "weak-jwt-secret-not-for-real-use",
}


class ConfigurationError(RuntimeError):
    """Settings could not be loaded. The message names fields and omits values."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str
    test_database_url: str | None = None
    dataset_dir: Path = PROJECT_ROOT / "twiggy_genie_v1"
    jwt_secret: str
    jwt_expire_minutes: int = 1440
    confirmation_ttl_minutes: int = 10
    gemini_api_key: str | None = None
    gemini_model: str = DEFAULT_GEMINI_MODEL
    sarvam_api_key: str | None = None
    sarvam_model: str = DEFAULT_SARVAM_MODEL
    genie_llm_provider: str = DEFAULT_GENIE_LLM_PROVIDER
    genie_conversation_ttl_minutes: int = 30
    genie_max_history_messages: int = 20
    genie_idempotency_ttl_minutes: int = 30
    genie_max_idempotency_records: int = 1000
    genie_mcp_timeout_seconds: float = 10
    genie_llm_timeout_seconds: float = 60
    genie_llm_max_context_chars: int = 12000
    genie_llm_max_output_chars: int = 4000

    @field_validator("dataset_dir", mode="before")
    @classmethod
    def empty_dataset_dir_uses_default(cls, value: object) -> object:
        if value is None or value == "":
            return PROJECT_ROOT / "twiggy_genie_v1"
        return value

    @field_validator("jwt_secret")
    @classmethod
    def jwt_secret_is_strong(cls, value: str) -> str:
        secret = value.strip()
        if not secret:
            raise ValueError("JWT_SECRET is required")
        if len(secret) < MIN_JWT_SECRET_LENGTH:
            raise ValueError("JWT_SECRET must be at least 32 characters")
        if secret.lower() in _WEAK_JWT_SECRETS or len(set(secret)) < 8:
            raise ValueError("JWT_SECRET is too weak")
        return secret

    @field_validator("gemini_api_key", mode="before")
    @classmethod
    def empty_gemini_key_is_unset(cls, value: object) -> object:
        if value is None:
            return None
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("gemini_api_key")
    @classmethod
    def gemini_key_is_not_a_placeholder(cls, value: str | None) -> str | None:
        return usable_gemini_api_key(value)

    @field_validator("gemini_model", mode="before")
    @classmethod
    def empty_gemini_model_uses_default(cls, value: object) -> object:
        if value is None or value == "":
            return DEFAULT_GEMINI_MODEL
        return value

    @field_validator("gemini_model")
    @classmethod
    def gemini_model_is_present(cls, value: str) -> str:
        model = value.strip()
        if not model:
            raise ValueError("GEMINI_MODEL is required")
        return model

    @field_validator("sarvam_api_key", mode="before")
    @classmethod
    def empty_sarvam_key_is_unset(cls, value: object) -> object:
        if value is None:
            return None
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("sarvam_api_key")
    @classmethod
    def sarvam_key_is_not_a_placeholder(cls, value: str | None) -> str | None:
        return usable_sarvam_api_key(value)

    @field_validator("sarvam_model", mode="before")
    @classmethod
    def empty_sarvam_model_uses_default(cls, value: object) -> object:
        if value is None or value == "":
            return DEFAULT_SARVAM_MODEL
        return value

    @field_validator("sarvam_model")
    @classmethod
    def sarvam_model_is_present(cls, value: str) -> str:
        model = value.strip()
        if not model:
            raise ValueError("SARVAM_MODEL is required")
        return model

    @field_validator("genie_llm_provider", mode="before")
    @classmethod
    def empty_provider_uses_default(cls, value: object) -> object:
        if value is None or value == "":
            return DEFAULT_GENIE_LLM_PROVIDER
        return value

    @field_validator("genie_llm_provider")
    @classmethod
    def provider_is_supported(cls, value: str) -> str:
        provider = value.strip().lower()
        if provider not in _GENIE_LLM_PROVIDERS:
            raise ValueError("GENIE_LLM_PROVIDER must be gemini or sarvam")
        return provider

    @field_validator("genie_conversation_ttl_minutes")
    @classmethod
    def conversation_ttl_is_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("GENIE_CONVERSATION_TTL_MINUTES must be at least 1")
        return value

    @field_validator("genie_max_history_messages")
    @classmethod
    def history_limit_is_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("GENIE_MAX_HISTORY_MESSAGES must be at least 1")
        return value

    @field_validator("genie_idempotency_ttl_minutes")
    @classmethod
    def idempotency_ttl_is_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("GENIE_IDEMPOTENCY_TTL_MINUTES must be at least 1")
        return value

    @field_validator("genie_max_idempotency_records")
    @classmethod
    def idempotency_limit_is_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("GENIE_MAX_IDEMPOTENCY_RECORDS must be at least 1")
        return value

    @field_validator("genie_mcp_timeout_seconds")
    @classmethod
    def mcp_timeout_is_positive(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("GENIE_MCP_TIMEOUT_SECONDS must be greater than 0")
        return value

    @field_validator("genie_llm_timeout_seconds")
    @classmethod
    def llm_timeout_is_positive(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("GENIE_LLM_TIMEOUT_SECONDS must be greater than 0")
        return value

    @field_validator("genie_llm_max_context_chars")
    @classmethod
    def llm_context_limit_is_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("GENIE_LLM_MAX_CONTEXT_CHARS must be at least 1")
        return value

    @field_validator("genie_llm_max_output_chars")
    @classmethod
    def llm_output_limit_is_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("GENIE_LLM_MAX_OUTPUT_CHARS must be at least 1")
        return value


def get_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        fields = sorted({str(item["loc"][0]) for item in exc.errors() if item.get("loc")})
        detail = ", ".join(fields) if fields else "settings"
        raise ConfigurationError(f"Invalid configuration for: {detail}") from None
