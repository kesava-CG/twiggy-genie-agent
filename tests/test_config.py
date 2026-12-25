import pytest
from pydantic import ValidationError

from backend.app.config import PROJECT_ROOT, ConfigurationError, Settings, get_settings
from tests.conftest import TEST_JWT_SECRET

TEST_DATABASE_URL = "postgresql+psycopg://twiggy:test-only-db-password@localhost:5432/twiggy"


def test_settings_read_database_url_from_environment(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("DATASET_DIR", "")
    settings = Settings(_env_file=None)
    assert settings.database_url.startswith("postgresql+psycopg://")
    assert settings.dataset_dir == PROJECT_ROOT / "twiggy_genie_v1"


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
