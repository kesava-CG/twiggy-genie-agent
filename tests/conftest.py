import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.orm import Session, sessionmaker

from backend.app.config import PROJECT_ROOT, Settings

# Tests always use a dedicated test secret, even if a local .env has another value.
TEST_JWT_SECRET = "test-only-jwt-secret-not-for-production-or-hs512-rejection-tests"
os.environ["JWT_SECRET"] = TEST_JWT_SECRET
from backend.app.db import drop_schema, make_engine
from backend.app.db_safety import require_dedicated_test_database
from backend.app.deps import get_db
from backend.app.genie.fake_llm import FakeLlmProvider
from backend.app.main import create_app
from backend.app.migrate import prepare_database
from backend.app.models import (
    Cart,
    CartItem,
    Dish,
    Order,
    OrderConfirmation,
    OrderItem,
    Profile,
    Restaurant,
    User,
)
from backend.app.services.dataset_loader import load_dataset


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
        yield db
    finally:
        db.close()
        transaction.rollback()
        connection.close()


@pytest.fixture(scope="session")
def dataset_dir():
    return PROJECT_ROOT / "twiggy_genie_v1"


def _clear_commerce_data(session: Session) -> None:
    for model in (
        OrderItem,
        Order,
        OrderConfirmation,
        CartItem,
        Cart,
        Profile,
        User,
        Dish,
        Restaurant,
    ):
        session.execute(delete(model))
    session.commit()


@pytest.fixture
def client(engine, dataset_dir) -> Iterator[TestClient]:
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    setup = factory()
    try:
        _clear_commerce_data(setup)
        load_dataset(setup, dataset_dir)
        setup.commit()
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
    app.state.genie_llm = _RepeatFakeLlm()
    with TestClient(app) as test_client:
        yield test_client

    cleanup = factory()
    try:
        _clear_commerce_data(cleanup)
    finally:
        cleanup.close()
