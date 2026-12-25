"""Application settings loaded from environment variables."""

from pathlib import Path

from pydantic import ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MIN_JWT_SECRET_LENGTH = 32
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


def get_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        fields = sorted({str(item["loc"][0]) for item in exc.errors() if item.get("loc")})
        detail = ", ".join(fields) if fields else "settings"
        raise ConfigurationError(f"Invalid configuration for: {detail}") from None
