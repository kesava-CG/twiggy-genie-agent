"""Keep evaluations off the application database."""

from sqlalchemy.engine.url import make_url

from backend.app.db_safety import DatabaseSafetyError


def require_evaluation_database(application_url: str, evaluation_url: str | None) -> str:
    """Return an isolated evaluation database URL, or refuse to run."""
    if not evaluation_url:
        raise DatabaseSafetyError(
            "TEST_DATABASE_URL is not set. Evaluations need an isolated database."
        )
    application = make_url(application_url)
    evaluation = make_url(evaluation_url)
    if not application.database or not evaluation.database:
        raise DatabaseSafetyError(
            "DATABASE_URL and the evaluation database URL must include a database name."
        )
    if evaluation.database == application.database:
        raise DatabaseSafetyError(
            "The evaluation database is the application database. "
            "Evaluations must not run against production."
        )
    if not (
        evaluation.database.endswith("_test") or evaluation.database.endswith("_eval")
    ):
        raise DatabaseSafetyError(
            "The evaluation database name must end with '_test' or '_eval'."
        )
    return evaluation_url
