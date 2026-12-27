"""Application settings loaded from environment variables."""

import ipaddress
from pathlib import Path
from urllib.parse import urlparse

from pydantic import ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MIN_JWT_SECRET_LENGTH = 32
DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"
DEFAULT_SARVAM_MODEL = "sarvam-105b"
DEFAULT_SARVAM_STT_MODEL = "saaras:v4"
DEFAULT_SARVAM_TTS_MODEL = "bulbul:v4-flash"
DEFAULT_SARVAM_STT_MODE = "codemix"
DEFAULT_SARVAM_STT_LANGUAGE = "unknown"
DEFAULT_SARVAM_SPEECH_TIMEOUT_SECONDS = 30.0
DEFAULT_GENIE_VOICE_MAX_AUDIO_BYTES = 2_000_000
DEFAULT_GENIE_VOICE_MAX_SECONDS = 25
DEFAULT_GENIE_LLM_PROVIDER = "gemini"
_GENIE_LLM_PROVIDERS = frozenset({"gemini", "sarvam"})
_SARVAM_STT_MODELS = frozenset({DEFAULT_SARVAM_STT_MODEL})
_SARVAM_TTS_MODELS = frozenset({DEFAULT_SARVAM_TTS_MODEL})
_SARVAM_STT_MODES = frozenset({"transcribe", "translate", "verbatim", "translit", "codemix"})
_SARVAM_STT_LANGUAGES = frozenset({"unknown", "en-IN", "te-IN"})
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
    sarvam_stt_model: str = DEFAULT_SARVAM_STT_MODEL
    sarvam_tts_model: str = DEFAULT_SARVAM_TTS_MODEL
    sarvam_stt_mode: str = DEFAULT_SARVAM_STT_MODE
    sarvam_stt_language: str = DEFAULT_SARVAM_STT_LANGUAGE
    sarvam_speech_timeout_seconds: float = DEFAULT_SARVAM_SPEECH_TIMEOUT_SECONDS
    genie_voice_max_audio_bytes: int = DEFAULT_GENIE_VOICE_MAX_AUDIO_BYTES
    genie_voice_max_seconds: int = DEFAULT_GENIE_VOICE_MAX_SECONDS
    genie_llm_provider: str = DEFAULT_GENIE_LLM_PROVIDER
    genie_conversation_ttl_minutes: int = 30
    genie_max_history_messages: int = 20
    genie_idempotency_ttl_minutes: int = 30
    genie_max_idempotency_records: int = 1000
    genie_mcp_timeout_seconds: float = 10
    genie_llm_timeout_seconds: float = 60
    genie_llm_max_context_chars: int = 12000
    genie_llm_max_output_chars: int = 4000
    app_env: str = "development"
    public_origin: str = "http://127.0.0.1:8000"
    mcp_allowed_hosts: str | None = None
    mcp_issuer_url: str | None = None
    mcp_resource_server_url: str | None = None
    trust_proxy_headers: bool = False
    forwarded_allow_ips: str = "127.0.0.1"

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

    @field_validator("sarvam_stt_model", mode="before")
    @classmethod
    def empty_sarvam_stt_model_uses_default(cls, value: object) -> object:
        if value is None or value == "":
            return DEFAULT_SARVAM_STT_MODEL
        return value

    @field_validator("sarvam_stt_model")
    @classmethod
    def sarvam_stt_model_is_supported(cls, value: str) -> str:
        model = value.strip()
        if model not in _SARVAM_STT_MODELS:
            raise ValueError("SARVAM_STT_MODEL must be saaras:v4")
        return model

    @field_validator("sarvam_tts_model", mode="before")
    @classmethod
    def empty_sarvam_tts_model_uses_default(cls, value: object) -> object:
        if value is None or value == "":
            return DEFAULT_SARVAM_TTS_MODEL
        return value

    @field_validator("sarvam_tts_model")
    @classmethod
    def sarvam_tts_model_is_supported(cls, value: str) -> str:
        model = value.strip()
        if model not in _SARVAM_TTS_MODELS:
            raise ValueError("SARVAM_TTS_MODEL must be bulbul:v4-flash")
        return model

    @field_validator("sarvam_stt_mode", mode="before")
    @classmethod
    def empty_sarvam_stt_mode_uses_default(cls, value: object) -> object:
        if value is None or value == "":
            return DEFAULT_SARVAM_STT_MODE
        return value

    @field_validator("sarvam_stt_mode")
    @classmethod
    def sarvam_stt_mode_is_supported(cls, value: str) -> str:
        mode = value.strip().lower()
        if mode not in _SARVAM_STT_MODES:
            raise ValueError("SARVAM_STT_MODE is not a supported Saaras mode")
        return mode

    @field_validator("sarvam_stt_language", mode="before")
    @classmethod
    def empty_sarvam_stt_language_uses_default(cls, value: object) -> object:
        if value is None or value == "":
            return DEFAULT_SARVAM_STT_LANGUAGE
        return value

    @field_validator("sarvam_stt_language")
    @classmethod
    def sarvam_stt_language_is_supported(cls, value: str) -> str:
        language = value.strip()
        if language not in _SARVAM_STT_LANGUAGES:
            raise ValueError("SARVAM_STT_LANGUAGE must be unknown, en-IN, or te-IN")
        return language

    @field_validator(
        "sarvam_speech_timeout_seconds",
        "genie_voice_max_audio_bytes",
        "genie_voice_max_seconds",
        mode="before",
    )
    @classmethod
    def empty_speech_limit_uses_default(cls, value: object, info) -> object:
        if value is None or value == "":
            defaults = {
                "sarvam_speech_timeout_seconds": DEFAULT_SARVAM_SPEECH_TIMEOUT_SECONDS,
                "genie_voice_max_audio_bytes": DEFAULT_GENIE_VOICE_MAX_AUDIO_BYTES,
                "genie_voice_max_seconds": DEFAULT_GENIE_VOICE_MAX_SECONDS,
            }
            return defaults[info.field_name]
        return value

    @field_validator("sarvam_speech_timeout_seconds")
    @classmethod
    def speech_timeout_is_positive(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("SARVAM_SPEECH_TIMEOUT_SECONDS must be greater than 0")
        return value

    @field_validator("genie_voice_max_audio_bytes")
    @classmethod
    def voice_audio_limit_is_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("GENIE_VOICE_MAX_AUDIO_BYTES must be at least 1")
        return value

    @field_validator("genie_voice_max_seconds")
    @classmethod
    def voice_duration_limit_is_supported(cls, value: int) -> int:
        if value < 1 or value > 30:
            raise ValueError("GENIE_VOICE_MAX_SECONDS must be between 1 and 30")
        return value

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

    @field_validator("app_env", mode="before")
    @classmethod
    def empty_app_env_uses_development(cls, value: object) -> object:
        if value is None or value == "":
            return "development"
        return value

    @field_validator("app_env")
    @classmethod
    def app_env_is_supported(cls, value: str) -> str:
        env = value.strip().lower()
        if env not in {"development", "production"}:
            raise ValueError("APP_ENV must be development or production")
        return env

    @field_validator("public_origin", mode="before")
    @classmethod
    def empty_public_origin_uses_local(cls, value: object) -> object:
        if value is None or value == "":
            return "http://127.0.0.1:8000"
        return value

    @field_validator("public_origin")
    @classmethod
    def public_origin_is_an_http_origin(cls, value: str) -> str:
        return _normalize_origin(value, "PUBLIC_ORIGIN")

    @field_validator(
        "mcp_allowed_hosts",
        "mcp_issuer_url",
        "mcp_resource_server_url",
        mode="before",
    )
    @classmethod
    def empty_mcp_setting_is_unset(cls, value: object) -> object:
        if value is None:
            return None
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("mcp_issuer_url")
    @classmethod
    def mcp_issuer_is_an_http_origin(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_origin(value, "MCP_ISSUER_URL")

    @field_validator("mcp_resource_server_url")
    @classmethod
    def mcp_resource_is_an_http_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlparse(value.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.query or parsed.fragment:
            raise ValueError("MCP_RESOURCE_SERVER_URL must be an http or https URL")
        return value.strip().rstrip("/")

    @field_validator("forwarded_allow_ips", mode="before")
    @classmethod
    def empty_forwarded_allow_ips_uses_local(cls, value: object) -> object:
        if value is None or value == "":
            return "127.0.0.1"
        return value

    @field_validator("forwarded_allow_ips")
    @classmethod
    def production_forwarded_allow_ips_are_explicit(cls, value: str, info) -> str:
        if info.data.get("app_env") == "production":
            return _production_forwarded_allow_ips(value)
        return value

    @model_validator(mode="after")
    def production_requires_explicit_sarvam(self) -> Settings:
        if self.app_env != "production":
            return self
        if self.genie_llm_provider != "sarvam":
            raise ValueError("Production requires GENIE_LLM_PROVIDER=sarvam")
        if usable_sarvam_api_key(self.sarvam_api_key) is None:
            raise ValueError("Production requires SARVAM_API_KEY")
        if not self.public_origin.startswith("https://"):
            raise ValueError("Production PUBLIC_ORIGIN must use https")
        if not self.resolved_mcp_issuer_url.startswith("https://"):
            raise ValueError("Production MCP_ISSUER_URL must use https")
        if not self.resolved_mcp_resource_server_url.startswith("https://"):
            raise ValueError("Production MCP_RESOURCE_SERVER_URL must use https")
        return self

    @property
    def resolved_mcp_issuer_url(self) -> str:
        return self.mcp_issuer_url or self.public_origin

    @property
    def resolved_mcp_resource_server_url(self) -> str:
        return self.mcp_resource_server_url or f"{self.public_origin}/mcp"

    @property
    def trusted_host_list(self) -> list[str]:
        """Exact hosts for Starlette. MCP keeps its own port-wildcard allowlist."""
        hosts: list[str] = []
        for item in self.mcp_allowed_host_list:
            host = item.removesuffix(":*")
            if host and host not in hosts:
                hosts.append(host)
        return hosts

    @property
    def mcp_allowed_host_list(self) -> list[str]:
        if self.mcp_allowed_hosts:
            return [item.strip() for item in self.mcp_allowed_hosts.split(",") if item.strip()]
        if self.app_env == "development" and self.public_origin == "http://127.0.0.1:8000":
            return ["127.0.0.1:*", "localhost:*", "[::1]:*", "testserver", "testserver:*"]
        return _hosts_for_origin(self.public_origin)

    @property
    def mcp_allowed_origin_list(self) -> list[str]:
        if self.app_env == "development" and self.public_origin == "http://127.0.0.1:8000":
            return [
                "http://127.0.0.1:*",
                "http://localhost:*",
                "http://[::1]:*",
                "http://testserver",
                "http://testserver:*",
            ]
        origin = self.public_origin
        parsed = urlparse(origin)
        hosts = [origin]
        if parsed.port is not None and parsed.hostname:
            hosts.append(f"{parsed.scheme}://{parsed.hostname}:*")
        return hosts


def _production_forwarded_allow_ips(value: str) -> str:
    """Accept only explicit proxy IP addresses or CIDRs in production."""
    entries = [item.strip() for item in value.split(",") if item.strip()]
    if not entries:
        raise ValueError("FORWARDED_ALLOW_IPS must list proxy IP addresses or CIDRs")
    normalized: list[str] = []
    for item in entries:
        if item == "*":
            raise ValueError("Production FORWARDED_ALLOW_IPS must not be *")
        try:
            if "/" in item:
                ipaddress.ip_network(item, strict=False)
            else:
                ipaddress.ip_address(item)
        except ValueError as exc:
            raise ValueError(
                "Production FORWARDED_ALLOW_IPS must list proxy IP addresses or CIDRs"
            ) from exc
        normalized.append(item)
    return ",".join(normalized)


def _normalize_origin(value: str, field_name: str) -> str:
    origin = value.strip().rstrip("/")
    parsed = urlparse(origin)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.path or parsed.query:
        raise ValueError(f"{field_name} must be an http or https origin")
    return origin


def _hosts_for_origin(origin: str) -> list[str]:
    parsed = urlparse(origin)
    hostname = parsed.hostname
    if not hostname:
        raise ValueError("PUBLIC_ORIGIN must include a host")
    host = f"[{hostname}]" if ":" in hostname else hostname
    hosts = [host, f"{host}:*"]
    if parsed.port is not None:
        hosts.append(f"{host}:{parsed.port}")
    return hosts


def get_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        fields = sorted({str(item["loc"][0]) for item in exc.errors() if item.get("loc")})
        detail = ", ".join(fields) if fields else "settings"
        raise ConfigurationError(f"Invalid configuration for: {detail}") from None
