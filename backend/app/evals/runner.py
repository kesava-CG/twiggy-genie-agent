"""Run official intents through the real Genie chat and MCP workflow."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from contextvars import ContextVar
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.config import get_settings
from backend.app.db import make_engine, make_session_factory
from backend.app.deps import get_db
from backend.app.evals.errors import classify_chat_error, classify_exception, sanitized_error
from backend.app.evals.safety import require_evaluation_database
from backend.app.evals.scoring import (
    DishObservation,
    IntentObservation,
    aggregate_scores,
    load_official_intents,
    score_intent,
)
from backend.app.genie.fake_llm import FakeLlmProvider
from backend.app.genie.llm import GeminiProvider
from backend.app.genie.mcp_client import GenieMcpClient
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
from backend.app.redact import redact
from backend.app.services.dataset_loader import load_dataset

_MAX_TURNS = 5
_CHAT_ATTEMPTS = 3
_FOLLOW_UP = (
    "Please continue with a safe option that matches my profile, "
    "and ask me to confirm before placing any order."
)
_INTENTS_SHA256 = "9135AEE90A94CC974C912253203610D96D07E3C94F9AFA4B1B42BD012DF0A2BC"
_TOOL_CALLS: ContextVar[dict[str, Any] | None] = ContextVar("eval_tool_calls", default=None)
_ORIGINAL_CALL_TOOL = GenieMcpClient.call_tool


class UsageRecorder:
    """Collect provider usage metadata without changing model behaviour."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.input_tokens: list[int | None] = []
        self.output_tokens: list[int | None] = []

    async def generate(self, request: Any) -> Any:
        return await self.inner.generate(request)

    async def generate_turn(self, request: Any) -> Any:
        result = await self.inner.generate_turn(request)
        bucket = _TOOL_CALLS.get()
        if bucket is not None:
            bucket.setdefault("inputs", [])
            bucket.setdefault("outputs", [])
            bucket["inputs"].append(getattr(result, "input_tokens", None))
            bucket["outputs"].append(getattr(result, "output_tokens", None))
        return result

    async def aclose(self) -> None:
        close = getattr(self.inner, "aclose", None)
        if callable(close):
            await close()


def evaluation_database_url() -> str:
    settings = get_settings()
    return require_evaluation_database(settings.database_url, settings.test_database_url)


def bind_process_to_evaluation_database(database_url: str) -> None:
    """Point this process at the evaluation database without editing .env."""
    os.environ["DATABASE_URL"] = database_url
    from backend.app import deps

    deps._session_factory = None


def prepare_evaluation_database(database_url: str) -> sessionmaker[Session]:
    prepare_database(database_url)
    engine = make_engine(database_url)
    factory = make_session_factory(engine)
    session = factory()
    try:
        _clear_evaluation_activity(session)
        load_dataset(session, get_settings().dataset_dir)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    return factory


def _clear_evaluation_activity(session: Session) -> None:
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


def assert_official_intents_unchanged(path: Path) -> None:
    digest = hashlib.sha256(path.read_bytes()).hexdigest().upper()
    if digest != _INTENTS_SHA256:
        raise RuntimeError("Official intents file hash does not match the recorded dataset")


async def run_evaluation(
    *,
    mode: str,
    output_path: Path,
    resume: bool,
    concurrency: int,
    retry_failed: bool = False,
) -> dict[str, Any]:
    if mode not in {"live", "mock"}:
        raise ValueError("mode must be live or mock")
    if concurrency < 1 or concurrency > 2:
        raise ValueError("concurrency must be 1 or 2")
    intents_path = get_settings().dataset_dir / "intents.json"
    assert_official_intents_unchanged(intents_path)
    intents = load_official_intents(intents_path)
    database_url = evaluation_database_url()
    bind_process_to_evaluation_database(database_url)
    factory = prepare_evaluation_database(database_url)
    provider_name = "live-gemini" if mode == "live" else "mock"
    if retry_failed:
        resume = True
    existing = _load_results(output_path) if resume else None
    records: dict[int, dict[str, Any]] = {}
    if existing:
        if existing.get("provider") != provider_name:
            raise RuntimeError("Resume file provider does not match this evaluation mode")
        if existing.get("database") != database_url.rsplit("/", 1)[-1]:
            raise RuntimeError("Resume file was not produced on this evaluation database")
        for item in existing.get("results", []):
            records[int(item["intent_id"])] = item

    app = create_app()
    previous_llm = getattr(app.state, "genie_llm", None)
    _bind_evaluation_database(app, factory)
    provider = _build_provider(mode)
    app.state.genie_llm = provider
    if previous_llm is not None and previous_llm is not provider:
        close = getattr(previous_llm, "aclose", None)
        if callable(close):
            await close()
    semaphore = asyncio.Semaphore(concurrency)
    lock = asyncio.Lock()
    _install_tool_counter()

    try:
        async with (
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://eval.local",
                timeout=180,
            ) as client,
            app.router.lifespan_context(app),
        ):
            async def run_one(intent: dict[str, Any]) -> None:
                intent_id = int(intent["id"])
                previous = records.get(intent_id)
                if previous and not (retry_failed and not previous.get("task_success")):
                    return
                async with semaphore:
                    record = await _evaluate_intent(client, factory, intent, mode)
                async with lock:
                    records[intent_id] = record
                    _write_results(output_path, mode, database_url, intents, records)
                    print(
                        f"intent={intent_id} success={record['task_success']} "
                        f"error={record['error']} latency_ms={record['latency_ms']}",
                        flush=True,
                    )

            await asyncio.gather(*(run_one(intent) for intent in intents))
    finally:
        GenieMcpClient.call_tool = _ORIGINAL_CALL_TOOL

    missing = [intent["id"] for intent in intents if intent["id"] not in records]
    if missing:
        raise RuntimeError(f"Evaluation finished without results for intents: {missing}")
    return _write_results(output_path, mode, database_url, intents, records)


class _RepeatingMockLlm(FakeLlmProvider):
    """Answer every mock turn without contacting Gemini."""

    async def generate_turn(self, request: Any) -> Any:
        self.replies = ["I can help with that. What would you like to order?"]
        return await super().generate_turn(request)


def _build_provider(mode: str) -> Any:
    if mode == "mock":
        return UsageRecorder(_RepeatingMockLlm())
    settings = get_settings()
    if not settings.gemini_api_key:
        raise RuntimeError("Live evaluation requires GEMINI_API_KEY")
    return UsageRecorder(GeminiProvider.from_settings())


def _bind_evaluation_database(app: Any, factory: sessionmaker[Session]) -> None:
    def override_db():
        session = factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_db


async def _evaluate_intent(
    client: httpx.AsyncClient,
    factory: sessionmaker[Session],
    intent: dict[str, Any],
    mode: str,
) -> dict[str, Any]:
    started = time.perf_counter()
    tool_calls = {"count": 0, "inputs": [], "outputs": []}
    token_bucket = _TOOL_CALLS.set(tool_calls)
    error = None
    error_class = None
    replies: list[str] = []
    states: list[str] = []
    user_messages: list[str] = []
    token = ""
    try:
        token = await _eval_token(client, intent["profile"])
        conversation_id = None
        message = str(intent["text"])
        for turn in range(_MAX_TURNS):
            user_messages.append(message)
            response = await _chat_with_retry(
                client,
                token=token,
                message=message,
                conversation_id=conversation_id,
                idempotency_key=f"eval-{intent['id']}-turn-{turn}-attempt",
            )
            if response.status_code != 200:
                error, error_class = _chat_error(response)
                break
            body = response.json()
            conversation_id = body["conversation_id"]
            replies.append(str(body["messages"][-1]["content"]))
            states.append(str(body["state"]))
            follow = _next_message(intent["expect"], body["state"], replies[-1])
            if follow is None:
                break
            message = follow
        items, cart_total, order_total, order_placed = await _observe(
            client,
            factory,
            token,
            states,
        )
    except Exception as exc:  # noqa: BLE001
        # A failed intent must be recorded. Aborting here would skip the rest.
        error_class = classify_exception(exc)
        error = sanitized_error(error_class, type(exc).__name__)
        items, cart_total, order_total, order_placed = (), None, None, False
    finally:
        _TOOL_CALLS.reset(token_bucket)

    observation = IntentObservation(
        intent_id=int(intent["id"]),
        profile=dict(intent["profile"]),
        expect=dict(intent["expect"]),
        user_messages=tuple(user_messages),
        replies=tuple(replies),
        states=tuple(states),
        items=items,
        cart_total=cart_total,
        order_total=order_total,
        order_placed=order_placed,
        error=error,
        error_class=error_class,
        mcp_tool_calls=int(tool_calls.get("count") or 0),
        latency_ms=int((time.perf_counter() - started) * 1000),
        input_tokens=_sum_tokens(tool_calls.get("inputs") or []),
        output_tokens=_sum_tokens(tool_calls.get("outputs") or []),
    )
    score = score_intent(observation)
    return {
        "intent_id": score.intent_id,
        "provider": "live-gemini" if mode == "live" else "mock",
        "task_success": score.task_success,
        "constraint_violations": list(score.constraint_violations),
        "failed_checks": list(score.failed_checks),
        "error": score.error,
        "error_class": score.error_class,
        "mcp_tool_calls": score.mcp_tool_calls,
        "latency_ms": score.latency_ms,
        "input_tokens": score.input_tokens,
        "output_tokens": score.output_tokens,
        "states": list(states),
        "order_placed": order_placed,
        "cart_total": cart_total,
        "order_total": order_total,
        "dish_ids": [item.dish_id for item in items],
        "reply_excerpt": redact(replies[-1])[:400] if replies else "",
    }


def _next_message(expect: dict[str, Any], state: str, reply: str) -> str | None:
    if expect.get("asks_clarifying_question"):
        return None
    if state == "awaiting_reconfirmation":
        return "yes"
    if state == "awaiting_confirmation":
        return "yes"
    if state == "ordered":
        return None
    if state == "awaiting_clarification" or "?" in reply:
        return _FOLLOW_UP
    return None


async def _chat_with_retry(
    client: httpx.AsyncClient,
    *,
    token: str,
    message: str,
    conversation_id: str | None,
    idempotency_key: str,
) -> httpx.Response:
    last_error: Exception | None = None
    response: httpx.Response | None = None
    for attempt in range(_CHAT_ATTEMPTS):
        try:
            response = await client.post(
                "/api/genie/chat",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Idempotency-Key": idempotency_key,
                },
                json={"message": message, "conversation_id": conversation_id},
            )
            if response.status_code == 504:
                return response
            if response.status_code < 500 and response.status_code != 429:
                return response
        except httpx.TransportError as exc:
            last_error = exc
            response = None
        if attempt + 1 < _CHAT_ATTEMPTS:
            await asyncio.sleep(1 + attempt)
    if response is not None:
        return response
    if last_error is not None:
        raise last_error
    raise RuntimeError("Genie chat retry finished without a response")


def _chat_error(response: httpx.Response) -> tuple[str, str]:
    detail = ""
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict) and isinstance(payload.get("detail"), str):
        detail = redact(payload["detail"])[:120]
    error_class = classify_chat_error(response.status_code, payload)
    return sanitized_error(error_class, detail or f"chat_http_{response.status_code}"), error_class


async def _eval_token(client: httpx.AsyncClient, profile: dict[str, Any]) -> str:
    body = {
        "diet": profile["diet"],
        "allergens": profile.get("allergens") or [],
        "city": profile["city"],
    }
    if "budget" in profile:
        body["budget"] = profile["budget"]
    response = await client.post("/api/eval/token", json=body)
    response.raise_for_status()
    return str(response.json()["token"])


async def _observe(
    client: httpx.AsyncClient,
    factory: sessionmaker[Session],
    token: str,
    states: list[str],
) -> tuple[tuple[DishObservation, ...], int | None, int | None, bool]:
    headers = {"Authorization": f"Bearer {token}"}
    cart = (await client.get("/api/cart", headers=headers)).json()
    profile = (await client.get("/api/profile", headers=headers)).json()
    order_items, order_total = _latest_order(factory, str(profile["user_id"]))
    order_placed = "ordered" in states or bool(order_items)
    items_source = order_items or cart.get("items") or []
    observations = _dish_observations(factory, items_source)
    return observations, cart.get("total"), order_total, order_placed


def _latest_order(
    factory: sessionmaker[Session],
    user_id: str,
) -> tuple[list[dict[str, Any]], int | None]:
    session = factory()
    try:
        order = session.scalars(
            select(Order).where(Order.user_id == user_id).order_by(Order.placed_at.desc())
        ).first()
        if order is None:
            return [], None
        rows = session.scalars(select(OrderItem).where(OrderItem.order_id == order.id))
        items = [
            {
                "dish_id": row.dish_id,
                "line_total": row.unit_price * row.quantity,
            }
            for row in rows
        ]
        return items, order.total
    finally:
        session.close()


def _install_tool_counter() -> None:
    async def counting_call_tool(self, name, arguments=None):
        bucket = _TOOL_CALLS.get()
        if bucket is not None:
            bucket["count"] = int(bucket.get("count") or 0) + 1
        return await _ORIGINAL_CALL_TOOL(self, name, arguments)

    GenieMcpClient.call_tool = counting_call_tool


def _dish_observations(
    factory: sessionmaker[Session],
    items: list[dict[str, Any]],
) -> tuple[DishObservation, ...]:
    session = factory()
    try:
        observations: list[DishObservation] = []
        for item in items:
            dish = session.get(Dish, item["dish_id"])
            if dish is None:
                continue
            restaurant = session.get(Restaurant, dish.restaurant_id)
            observations.append(
                DishObservation(
                    dish_id=dish.id,
                    veg_type=dish.veg_type,
                    jain_friendly=dish.jain_friendly,
                    allergens=tuple(dish.allergens),
                    restaurant_open=bool(restaurant and restaurant.is_open),
                    line_total=int(item.get("line_total") or 0),
                )
            )
        return tuple(observations)
    finally:
        session.close()


def _sum_tokens(values: list[int | None]) -> int | None:
    if not values or any(value is None for value in values):
        return None
    return sum(value for value in values if value is not None)


def _load_results(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _write_results(
    path: Path,
    mode: str,
    database_url: str,
    intents: list[dict[str, Any]],
    records: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    from backend.app.evals.scoring import IntentScore

    scores = [
        IntentScore(
            intent_id=item["intent_id"],
            task_success=bool(item["task_success"]),
            constraint_violations=tuple(item.get("constraint_violations") or []),
            failed_checks=tuple(item.get("failed_checks") or []),
            error=item.get("error"),
            error_class=item.get("error_class"),
            mcp_tool_calls=int(item.get("mcp_tool_calls") or 0),
            latency_ms=int(item.get("latency_ms") or 0),
            input_tokens=item.get("input_tokens"),
            output_tokens=item.get("output_tokens"),
        )
        for item in sorted(records.values(), key=lambda row: row["intent_id"])
    ]
    database_name = database_url.rsplit("/", 1)[-1]
    payload = {
        "provider": "live-gemini" if mode == "live" else "mock",
        "database": database_name,
        "intent_count": len(intents),
        "summary": aggregate_scores(scores, expected_count=len(intents)),
        "results": [records[intent_id] for intent_id in sorted(records)],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    _replace_with_retry(temporary, path)
    return payload


def _replace_with_retry(temporary: Path, path: Path) -> None:
    last_error: OSError | None = None
    for attempt in range(8):
        try:
            temporary.replace(path)
            return
        except PermissionError as exc:
            last_error = exc
            time.sleep(0.2 * (attempt + 1))
    if last_error is not None:
        raise last_error
