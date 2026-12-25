"""Guards that keep destructive test setup off the application database."""

from sqlalchemy.engine.url import make_url


class DatabaseSafetyError(ValueError):
    """The test database URL is missing or is not a dedicated test database."""


def require_dedicated_test_database(application_url: str, test_url: str | None) -> str:
    """Return the test URL only when it cannot target the application database."""
    if not test_url:
        raise DatabaseSafetyError("TEST_DATABASE_URL is not set. Copy .env.example to .env.")

    application = make_url(application_url)
    test = make_url(test_url)
    if not application.database or not test.database:
        raise DatabaseSafetyError("DATABASE_URL and TEST_DATABASE_URL must include a database name.")

    if test.database == application.database:
        raise DatabaseSafetyError(
            "TEST_DATABASE_URL points at the application database. "
            "Tests drop schema and must use a dedicated test database."
        )

    if not test.database.endswith("_test"):
        raise DatabaseSafetyError(
            "TEST_DATABASE_URL must use a dedicated database whose name ends with '_test'."
        )

    return test_url
