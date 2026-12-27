"""Apply Alembic migrations. Existing catalogue tables are stamped, not recreated."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from backend.app.config import PROJECT_ROOT
from backend.app.db import make_engine

BASELINE_REVISION = "0001_initial_schema"
HEAD_REVISION = "0003_profile_display_name"
EXPECTED_TABLES = frozenset(
    {
        "users",
        "profiles",
        "restaurants",
        "dishes",
        "carts",
        "cart_items",
        "order_confirmations",
        "orders",
        "order_items",
    }
)


def alembic_config(database_url: str) -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    return config


def prepare_database(database_url: str) -> None:
    """Upgrade an empty database, or stamp a matching pre-migration schema.

    Catalogue rows are left in place. A partial schema is refused.
    """
    engine = make_engine(database_url)
    try:
        tables = set(inspect(engine).get_table_names())
    finally:
        engine.dispose()

    if "alembic_version" in tables:
        command.upgrade(alembic_config(database_url), "head")
        return

    present = tables & EXPECTED_TABLES
    if not present:
        command.upgrade(alembic_config(database_url), "head")
        return
    if present != EXPECTED_TABLES:
        missing = ", ".join(sorted(EXPECTED_TABLES - present))
        raise RuntimeError(
            "Database has a partial schema and no migration history. "
            f"Missing tables: {missing}."
        )
    command.stamp(alembic_config(database_url), BASELINE_REVISION)
    command.upgrade(alembic_config(database_url), "head")


def script_directory() -> Path:
    return PROJECT_ROOT / "migrations"
