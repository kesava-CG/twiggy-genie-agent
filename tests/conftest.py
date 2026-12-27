import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.config import PROJECT_ROOT, Settings

# Tests always use a dedicated test secret, even if a local .env has another value.
TEST_JWT_SECRET = "test-only-jwt-secret-not-for-production-or-hs512-rejection-tests"
os.environ["JWT_SECRET"] = TEST_JWT_SECRET
from backend.app.config import get_settings
from backend.app.db import drop_schema, make_engine
from backend.app.db_safety import require_dedicated_test_database
from backend.app.deps import get_db
from backend.app.genie.fake_llm import FakeLlmProvider
from backend.app.genie.idempotency import IdempotencyStore
from backend.app.genie.memory import ConversationStore
from backend.app.genie.tool_journal import ToolJournal
from backend.app.main import create_app
from backend.app.migrate import prepare_database
from backend.app.models import (
    Cart,
    CartItem,
    Dish,
    GenieConversation,
    GenieIdempotencyRecord,
    GenieMessage,
    GenieToolJournalEntry,
    Order,
    OrderConfirmation,
    OrderItem,
    Profile,
    Restaurant,
    User,
)
from backend.app.services.dataset_loader import catalogue_counts, load_dataset, read_catalogue


class _BlockedSpeechProvider:
    """Keep the automated suite from making live Sarvam speech calls."""

    async def transcribe(self, *args, **kwargs):
        raise RuntimeError("Live speech transcription is disabled in tests")

    async def synthesize(self, *args, **kwargs):
        raise RuntimeError("Live speech synthesis is disabled in tests")

    async def synthesize_stream(self, *args, **kwargs):
        raise RuntimeError("Live speech synthesis is disabled in tests")
        if False:  # pragma: no cover
            yield b""


class _RepeatFakeLlm(FakeLlmProvider):
    """Keep returning a deterministic assistant reply during chat tests."""

    async def generate_turn(self, request):
        if not self.turns:
            self.replies = ["Fake Genie reply"]
        return await super().generate_turn(request)


def _test_database_url() -> str:
    os.environ["JWT_SECRET"] = TEST_JWT_SECRET
    settings = Settings()
    test_url = os.environ.get("TEST_DATABASE_URL") or settings.test_database_url
    return require_dedicated_test_database(settings.database_url, test_url)


@pytest.fixture(scope="session")
def engine():
    engine = make_engine(_test_database_url())
    drop_schema(engine)
    prepare_database(_test_database_url())
    yield engine
    drop_schema(engine)
    engine.dispose()


@pytest.fixture
def session(engine) -> Iterator[Session]:
    connection = engine.connect()
    transaction = connection.begin()
    db = Session(bind=connection, expire_on_commit=False)
    try:
        # Catalogue stays committed for client tests. Loader tests still start
        # from an empty catalogue inside this rolled-back transaction.
        db.execute(delete(Dish))
        db.execute(delete(Restaurant))
        yield db
    finally:
        db.close()
        transaction.rollback()
        connection.close()


@pytest.fixture(scope="session")
def dataset_dir():
    return PROJECT_ROOT / "twiggy_genie_v1"


def bind_test_genie_state(app, factory) -> None:
    """Point Genie stores at the dedicated test database."""
    settings = get_settings()
    app.state.genie_store = ConversationStore(
        ttl_minutes=settings.genie_conversation_ttl_minutes,
        max_messages=settings.genie_max_history_messages,
        session_factory=factory,
    )
    app.state.genie_idempotency = IdempotencyStore(
        ttl_minutes=settings.genie_idempotency_ttl_minutes,
        max_records=settings.genie_max_idempotency_records,
        session_factory=factory,
    )
    app.state.genie_tool_journal = ToolJournal(session_factory=factory)
    app.state.db_session_factory = factory
    app.state.genie_speech = _BlockedSpeechProvider()


def _clear_commerce_data(session: Session) -> None:
    """Remove per-test commerce rows. Catalogue rows stay loaded between tests."""
    for model in (
        GenieToolJournalEntry,
        GenieMessage,
        GenieConversation,
        GenieIdempotencyRecord,
        OrderItem,
        Order,
        OrderConfirmation,
        CartItem,
        Cart,
        Profile,
        User,
    ):
        session.execute(delete(model))
    session.commit()


def _prepare_catalogue(session: Session, dataset_dir) -> None:
    restaurants, dishes = read_catalogue(dataset_dir)
    if catalogue_counts(session) == (0, 0):
        load_dataset(session, dataset_dir)
        session.commit()
        return
    stored_restaurants = {row.id: row for row in session.scalars(select(Restaurant))}
    stored_dishes = {row.id: row for row in session.scalars(select(Dish))}
    if set(stored_restaurants) != {row.id for row in restaurants} or set(stored_dishes) != {
        row.id for row in dishes
    }:
        raise RuntimeError("Test catalogue ids do not match the official dataset")
    for source in restaurants:
        stored = stored_restaurants[source.id]
        if (
            stored.name != source.name
            or stored.city != source.city
            or stored.cuisine != source.cuisine
            or stored.description != source.description
            or stored.lat != source.lat
            or stored.lng != source.lng
            or stored.rating != source.rating
            or stored.open_hours != source.open_hours
            or stored.is_open != source.is_open
            or stored.price_band != source.price_band
        ):
            stored.name = source.name
            stored.city = source.city
            stored.cuisine = source.cuisine
            stored.description = source.description
            stored.lat = source.lat
            stored.lng = source.lng
            stored.rating = source.rating
            stored.open_hours = source.open_hours
            stored.is_open = source.is_open
            stored.price_band = source.price_band
    for source in dishes:
        stored = stored_dishes[source.id]
        if (
            stored.restaurant_id != source.restaurant_id
            or stored.name != source.name
            or stored.veg_type != source.veg_type
            or stored.jain_friendly != source.jain_friendly
            or stored.spice_level != source.spice_level
            or stored.allergens != source.allergens
            or stored.price != source.price
            or stored.prep_minutes != source.prep_minutes
            or stored.rating != source.rating
        ):
            stored.restaurant_id = source.restaurant_id
            stored.name = source.name
            stored.veg_type = source.veg_type
            stored.jain_friendly = source.jain_friendly
            stored.spice_level = source.spice_level
            stored.allergens = source.allergens
            stored.price = source.price
            stored.prep_minutes = source.prep_minutes
            stored.rating = source.rating
    session.commit()


@pytest.fixture
def client(engine, dataset_dir) -> Iterator[TestClient]:
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    setup = factory()
    try:
        _clear_commerce_data(setup)
        _prepare_catalogue(setup, dataset_dir)
    finally:
        setup.close()

    def override_db() -> Iterator[Session]:
        db = factory()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    app = create_app()
    app.dependency_overrides[get_db] = override_db
    bind_test_genie_state(app, factory)
    app.state.genie_llm = _RepeatFakeLlm()
    with TestClient(app) as test_client:
        yield test_client

    cleanup = factory()
    try:
        _clear_commerce_data(cleanup)
        _prepare_catalogue(cleanup, dataset_dir)
    finally:
        cleanup.close()
