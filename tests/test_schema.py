from sqlalchemy import inspect, text

from backend.app.migrate import HEAD_REVISION


def test_schema_has_the_required_tables(engine):
    tables = set(inspect(engine).get_table_names())
    assert {
        "users",
        "profiles",
        "restaurants",
        "dishes",
        "carts",
        "cart_items",
        "order_confirmations",
        "orders",
        "order_items",
        "genie_conversations",
        "genie_messages",
        "genie_idempotency_records",
        "genie_tool_journal",
        "alembic_version",
    } <= tables


def test_migrations_are_at_the_head_revision(engine):
    with engine.connect() as connection:
        revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert revision == HEAD_REVISION


def test_profiles_include_an_optional_display_name(engine):
    columns = {column["name"]: column for column in inspect(engine).get_columns("profiles")}
    assert "display_name" in columns
    assert columns["display_name"]["nullable"] is True


def test_one_confirmation_can_create_only_one_order(engine):
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                """
                SELECT 1
                FROM pg_constraint
                WHERE conname = 'uq_orders_confirmation_id'
                """
            )
        ).fetchall()
    assert rows, "orders.confirmation_id must be unique"


def test_each_user_has_at_most_one_cart(engine):
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                """
                SELECT 1
                FROM pg_constraint
                WHERE conname = 'uq_carts_user_id'
                """
            )
        ).fetchall()
    assert rows, "carts.user_id must be unique"
