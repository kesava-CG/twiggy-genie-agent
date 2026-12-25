import pytest

from backend.app.config import Settings
from backend.app.db_safety import DatabaseSafetyError, require_dedicated_test_database

APP_URL = "postgresql+psycopg://twiggy:test-only-db-password@localhost:5432/twiggy"
TEST_URL = "postgresql+psycopg://twiggy:test-only-db-password@localhost:5432/twiggy_test"


def test_dedicated_test_database_is_accepted():
    assert require_dedicated_test_database(APP_URL, TEST_URL) == TEST_URL


def test_configured_urls_use_a_dedicated_test_database():
    settings = Settings()
    accepted = require_dedicated_test_database(settings.database_url, settings.test_database_url)
    assert accepted == settings.test_database_url
    assert accepted.endswith("/twiggy_test")


def test_missing_test_database_url_is_rejected():
    with pytest.raises(DatabaseSafetyError, match="TEST_DATABASE_URL is not set"):
        require_dedicated_test_database(APP_URL, None)


def test_test_url_pointing_at_the_application_database_is_rejected():
    with pytest.raises(DatabaseSafetyError, match="application database"):
        require_dedicated_test_database(APP_URL, APP_URL)


def test_same_database_name_on_another_host_is_rejected():
    other_host = "postgresql+psycopg://twiggy:test-only-db-password@127.0.0.1:5432/twiggy"
    with pytest.raises(DatabaseSafetyError, match="application database"):
        require_dedicated_test_database(APP_URL, other_host)


def test_database_name_without_test_suffix_is_rejected():
    other = "postgresql+psycopg://twiggy:test-only-db-password@localhost:5432/twiggy_shadow"
    with pytest.raises(DatabaseSafetyError, match="ends with '_test'"):
        require_dedicated_test_database(APP_URL, other)
