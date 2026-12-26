"""Verify Genie state survives a real application-process restart."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import sessionmaker

from backend.app.genie.llm_tools import ToolProposal
from backend.app.genie.tool_journal import ToolJournal
from backend.app.genie.tool_policy import (
    DEFAULT_SCHEMAS,
    allowed_tools_for_state,
    validate_proposal,
)
from backend.app.models import GenieToolJournalEntry, Order
from tests.conftest import (
    TEST_JWT_SECRET,
    _clear_commerce_data,
    _prepare_catalogue,
    _test_database_url,
)


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _child_env(port: int, mode: str) -> dict[str, str]:
    env = os.environ.copy()
    env["DATABASE_URL"] = _test_database_url()
    env["JWT_SECRET"] = TEST_JWT_SECRET
    env["APP_ENV"] = "development"
    env["RESTART_PORT"] = str(port)
    env["RESTART_FAKE_MODE"] = mode
    return env


def _start(port: int, mode: str) -> subprocess.Popen[bytes]:
    process = subprocess.Popen(
        [sys.executable, "tests/restart_app.py"],
        cwd=os.getcwd(),
        env=_child_env(port, mode),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + 20
    while time.time() < deadline:
        if process.poll() is not None:
            raise RuntimeError("Restart verification server exited during startup")
        try:
            response = httpx.get(f"http://127.0.0.1:{port}/health", timeout=1)
            if response.status_code == 200:
                return process
        except httpx.HTTPError:
            time.sleep(0.1)
    process.kill()
    raise RuntimeError("Restart verification server did not start")


def _stop(process: subprocess.Popen[bytes]) -> None:
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    assert process.poll() is not None


@pytest.fixture
def prepared_test_database(engine, dataset_dir) -> Iterator[None]:
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    try:
        _clear_commerce_data(session)
        _prepare_catalogue(session, dataset_dir)
    finally:
        session.close()
    yield
    cleanup = factory()
    try:
        _clear_commerce_data(cleanup)
        _prepare_catalogue(cleanup, dataset_dir)
    finally:
        cleanup.close()


def _register(base: str, email: str) -> dict[str, str]:
    response = httpx.post(
        f"{base}/api/auth/register",
        json={
            "email": email,
            "password": "correct-horse",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 5000,
            "address": "12 MG Road",
            "lat": 12.9716,
            "lng": 77.5946,
        },
        timeout=10,
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _cart_quantity(base: str, headers: dict[str, str]) -> int:
    cart = httpx.get(f"{base}/api/cart", headers=headers, timeout=10)
    assert cart.status_code == 200, cart.text
    items = cart.json()["items"]
    return sum(item["quantity"] for item in items if item["dish_id"] == "D0001")


def test_genie_state_survives_a_separate_process_restart(prepared_test_database, engine):
    port = _free_port()
    first = _start(port, "add")
    first_pid = first.pid
    base = f"http://127.0.0.1:{port}"
    try:
        headers = _register(base, "restart-process@example.com")
        chat = httpx.post(
            f"{base}/api/genie/chat",
            headers={**headers, "Idempotency-Key": "restart-add-key"},
            json={"message": "add dosa"},
            timeout=20,
        )
        assert chat.status_code == 200, chat.text
        original = chat.json()
        conversation_id = original["conversation_id"]
        assert _cart_quantity(base, headers) == 1

        preview = httpx.post(f"{base}/api/orders/preview", headers=headers, json={}, timeout=10)
        assert preview.status_code == 200, preview.text
        confirmation_id = preview.json()["confirmation_id"]
        placed = httpx.post(
            f"{base}/api/orders",
            headers=headers,
            json={"confirmation_id": confirmation_id},
            timeout=10,
        )
        assert placed.status_code == 200, placed.text
        order_id = placed.json()["id"]
    finally:
        _stop(first)

    assert first_pid != 0
    second = _start(port, "add")
    try:
        assert second.pid != first_pid
        restored = httpx.get(
            f"{base}/api/genie/conversations/{conversation_id}",
            headers=headers,
            timeout=10,
        )
        assert restored.status_code == 200, restored.text
        assert restored.json()["messages"] == original["messages"]

        retry = httpx.post(
            f"{base}/api/genie/chat",
            headers={**headers, "Idempotency-Key": "restart-add-key"},
            json={"message": "add dosa"},
            timeout=20,
        )
        assert retry.status_code == 200, retry.text
        assert retry.json() == original
        # Placement already cleared the cart. A retry must not add the dish again.
        assert _cart_quantity(base, headers) == 0

        orders = httpx.get(f"{base}/api/orders", headers=headers, timeout=10)
        assert orders.status_code == 200
        assert [item["id"] for item in orders.json()] == [order_id]

        replay = httpx.post(
            f"{base}/api/orders",
            headers=headers,
            json={"confirmation_id": confirmation_id},
            timeout=10,
        )
        assert replay.status_code >= 400
        orders_again = httpx.get(f"{base}/api/orders", headers=headers, timeout=10)
        assert [item["id"] for item in orders_again.json()] == [order_id]
    finally:
        _stop(second)

    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    try:
        journal_rows = session.scalars(select(GenieToolJournalEntry)).all()
        assert len(journal_rows) == 1
        assert journal_rows[0].status == "completed"
        assert journal_rows[0].tool_name == "add_to_cart"
        assert session.scalar(select(func.count()).select_from(Order)) == 1
    finally:
        session.close()


def test_uncertain_tool_execution_is_reconciled_after_restart(prepared_test_database, engine):
    port = _free_port()
    first = _start(port, "reply")
    base = f"http://127.0.0.1:{port}"
    try:
        headers = _register(base, "restart-uncertain@example.com")
        created = httpx.post(
            f"{base}/api/genie/chat",
            headers={**headers, "Idempotency-Key": "restart-start-key"},
            json={"message": "hello"},
            timeout=20,
        )
        assert created.status_code == 200, created.text
        conversation_id = created.json()["conversation_id"]
        added = httpx.post(
            f"{base}/api/cart/items",
            headers=headers,
            json={"dish_id": "D0001", "quantity": 1},
            timeout=10,
        )
        assert added.status_code == 200, added.text
        profile = httpx.get(f"{base}/api/profile", headers=headers, timeout=10)
        user_id = profile.json()["user_id"]
        validated = validate_proposal(
            ToolProposal(
                name="add_to_cart",
                arguments={"dish_id": "D0001", "quantity": 1},
                call_id="add",
            ),
            allowed=allowed_tools_for_state("collecting"),
            schemas=DEFAULT_SCHEMAS,
        )
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        ToolJournal(session_factory=factory).mark_uncertain(
            user_id=user_id,
            conversation_id=conversation_id,
            idempotency_key="restart-uncertain-key",
            call_identity="add",
            fingerprint=validated.fingerprint,
            tool_name="add_to_cart",
        )
    finally:
        _stop(first)

    second = _start(port, "add")
    try:
        retry = httpx.post(
            f"{base}/api/genie/chat",
            headers={**headers, "Idempotency-Key": "restart-uncertain-key"},
            json={"message": "add dosa", "conversation_id": conversation_id},
            timeout=20,
        )
        assert retry.status_code == 200, retry.text
        assert _cart_quantity(base, headers) == 1
        orders = httpx.get(f"{base}/api/orders", headers=headers, timeout=10)
        assert orders.json() == []
    finally:
        _stop(second)

    with engine.connect() as connection:
        status = connection.execute(
            text(
                """
                SELECT status FROM genie_tool_journal
                WHERE conversation_id = :conversation_id
                  AND idempotency_key = :idempotency_key
                """
            ),
            {
                "conversation_id": conversation_id,
                "idempotency_key": "restart-uncertain-key",
            },
        ).scalar_one()
    assert status == "completed"
