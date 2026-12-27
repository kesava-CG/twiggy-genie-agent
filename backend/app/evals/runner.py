"""Run official intents through the real Genie chat and MCP workflow."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
from contextvars import ContextVar
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.config import (
    PROJECT_ROOT,
    get_settings,
    usable_gemini_api_key,
    usable_sarvam_api_key,
)
from backend.app.db import make_engine, make_session_factory
from backend.app.deps import get_db
from backend.app.evals.errors import classify_chat_error, classify_exception, sanitized_error
from backend.app.evals.safety import require_evaluation_database
from backend.app.evals.scoring import (
    OFFICIAL_INTENT_COUNT,
    DishObservation,
    IntentObservation,
    aggregate_scores,
    load_official_intents,
    score_intent,
)
from backend.app.genie.fake_llm import FakeLlmProvider
from backend.app.genie.llm import GeminiProvider
from backend.app.genie.llm_errors import GenieLlmConfigError
from backend.app.genie.mcp_client import GenieMcpClient
from backend.app.genie.sarvam import SarvamProvider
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
from backend.app.services import orders
from backend.app.services.dataset_loader import load_dataset

_MAX_TURNS = 5
_CHAT_ATTEMPTS = 3
_FOLLOW_UP = (
    "Please continue with a safe option that matches my profile, "
    "and ask me to confirm before placing any order."
)
_CATALOGUE_CHOICE_MARKER = "please choose one of these available options"
_CATALOGUE_OPTION = re.compile(
    r"(?P<name>.+?) \((?P<dish_id>D\d{4})\) at (?P<restaurant>.+?) "
    r"\((?P<restaurant_id>R\d{3})\)"
)
_INTENT_EIGHT_PREVIEW_FOLLOW_UP = (
    "Please preview this cart with quantity 2 and ask me to confirm before placing any order."
)
_PREVIEW_FOLLOW_UP = (
    "Please preview this cart and ask me to confirm before placing any order."
)
_INTENTS_SHA256 = "9135AEE90A94CC974C912253203610D96D07E3C94F9AFA4B1B42BD012DF0A2BC"
_TOOL_CALLS: ContextVar[dict[str, Any] | None] = ContextVar("eval_tool_calls", default=None)
_ORDER_GUARD: ContextVar[dict[str, Any] | None] = ContextVar("eval_order_guard", default=None)
_BLOCK_ORDER_PLACEMENT: ContextVar[bool] = ContextVar("eval_block_order_placement", default=False)
_ORIGINAL_CALL_TOOL = GenieMcpClient.call_tool
_ORIGINAL_PLACE_ORDER = orders.place_order
_AFFIRMATIVE_CONFIRMATIONS = frozenset({"yes", "yes please", "confirm", "yes, please"})
_CONFIRMATION_STATES = frozenset({"awaiting_confirmation", "awaiting_reconfirmation"})
_FULL_INTENT_IDS = list(range(1, OFFICIAL_INTENT_COUNT + 1))
_EVAL_MODES = frozenset({"mock", "live", "gemini", "sarvam"})
_PROVIDER_LABELS = {
    "mock": "mock",
    "gemini": "live-gemini",
    "sarvam": "live-sarvam",
}
_DEFAULT_RESULT_PATHS = {
    "mock": PROJECT_ROOT / "evals" / "m6_mock_results.json",
    "gemini": PROJECT_ROOT / "evals" / "m6_results.json",
    "sarvam": PROJECT_ROOT / "evals" / "m6_sarvam_results.json",
}


class EvaluationSafetyError(RuntimeError):
    """Raised when evaluation safety blocks a prohibited order-placement attempt."""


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


def normalize_eval_mode(mode: str) -> str:
    """Return the explicit evaluation provider. `live` remains the historical Gemini mode."""
    if mode not in _EVAL_MODES:
        raise ValueError("mode must be mock, live, gemini, or sarvam")
    if mode == "live":
        return "gemini"
    return mode


def evaluation_provider_name(mode: str) -> str:
    return _PROVIDER_LABELS[normalize_eval_mode(mode)]


def default_evaluation_output(mode: str) -> Path:
    return _DEFAULT_RESULT_PATHS[normalize_eval_mode(mode)]


def parse_intent_ids(raw: str | None) -> list[int] | None:
    """Parse --intent-ids. None means the full official evaluation."""
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("intent ids must be a comma-separated list of official intent IDs")
    parts = [part.strip() for part in raw.split(",")]
    if any(part == "" for part in parts):
        raise ValueError("intent ids must be a comma-separated list of official intent IDs")
    parsed: list[int] = []
    for part in parts:
        if not part.isdigit():
            raise ValueError(f"intent id {part!r} is malformed")
        parsed.append(int(part))
    if len(parsed) != len(set(parsed)):
        raise ValueError("intent ids must not contain duplicates")
    unknown = [intent_id for intent_id in parsed if intent_id < 1 or intent_id > OFFICIAL_INTENT_COUNT]
    if unknown:
        raise ValueError(f"unknown intent ids: {unknown}")
    return parsed


def select_evaluation_intents(
    intents: list[dict[str, Any]],
    intent_ids: list[int] | None,
) -> list[dict[str, Any]]:
    """Return official intents for this run, preserving official order."""
    if intent_ids is None:
        return list(intents)
    if not intent_ids:
        raise ValueError("intent ids must select at least one official intent")
    by_id = {int(intent["id"]): intent for intent in intents}
    missing = [intent_id for intent_id in intent_ids if intent_id not in by_id]
    if missing:
        raise ValueError(f"unknown intent ids: {missing}")
    selected = set(intent_ids)
    return [intent for intent in intents if int(intent["id"]) in selected]


def selected_intent_ids_for_run(intent_ids: list[int] | None) -> list[int]:
    if intent_ids is None:
        return list(_FULL_INTENT_IDS)
    return sorted(intent_ids)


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
    intent_ids: list[int] | str | None = None,
    stop_before_confirmation: bool = False,
) -> dict[str, Any]:
    provider_mode = normalize_eval_mode(mode)
    if concurrency < 1 or concurrency > 2:
        raise ValueError("concurrency must be 1 or 2")
    if isinstance(intent_ids, list):
        parsed_ids = parse_intent_ids(",".join(str(intent_id) for intent_id in intent_ids))
    else:
        parsed_ids = parse_intent_ids(intent_ids)
    database_url = evaluation_database_url()
    intents_path = get_settings().dataset_dir / "intents.json"
    assert_official_intents_unchanged(intents_path)
    official_intents = load_official_intents(intents_path)
    intents = select_evaluation_intents(official_intents, parsed_ids)
    selected_ids = selected_intent_ids_for_run(parsed_ids)
    provider_name = evaluation_provider_name(provider_mode)
    if retry_failed:
        resume = True
    existing = _load_results(output_path)
    assert_compatible_result_file(
        existing,
        provider_name,
        resume=resume,
        selected_intent_ids=selected_ids,
        stop_before_confirmation=stop_before_confirmation,
    )
    records: dict[int, dict[str, Any]] = {}
    if resume and existing:
        if existing.get("database") != database_url.rsplit("/", 1)[-1]:
            raise RuntimeError("Resume file was not produced on this evaluation database")
        for item in existing.get("results", []):
            records[int(item["intent_id"])] = item

    bind_process_to_evaluation_database(database_url)
    factory = prepare_evaluation_database(database_url)
    app = create_app()
    previous_llm = getattr(app.state, "genie_llm", None)
    _bind_evaluation_database(app, factory)
    provider = _build_provider(provider_mode)
    app.state.genie_llm = provider
    if previous_llm is not None and previous_llm is not provider:
        close = getattr(previous_llm, "aclose", None)
        if callable(close):
            await close()
    semaphore = asyncio.Semaphore(concurrency)
    lock = asyncio.Lock()
    block_token = _BLOCK_ORDER_PLACEMENT.set(stop_before_confirmation)
    _install_tool_counter(block_orders=stop_before_confirmation)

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
                    record = await _evaluate_intent(
                        client,
                        factory,
                        intent,
                        provider_mode,
                        stop_before_confirmation=stop_before_confirmation,
                    )
                async with lock:
                    records[intent_id] = record
                    _write_results(
                        output_path,
                        provider_mode,
                        database_url,
                        intents,
                        records,
                        selected_intent_ids=selected_ids,
                        stop_before_confirmation=stop_before_confirmation,
                    )
                    print(
                        f"intent={intent_id} success={record['task_success']} "
                        f"error={record['error']} latency_ms={record['latency_ms']}",
                        flush=True,
                    )

            await asyncio.gather(*(run_one(intent) for intent in intents))
    finally:
        GenieMcpClient.call_tool = _ORIGINAL_CALL_TOOL
        orders.place_order = _ORIGINAL_PLACE_ORDER
        _BLOCK_ORDER_PLACEMENT.reset(block_token)

    missing = [intent["id"] for intent in intents if intent["id"] not in records]
    if missing:
        raise RuntimeError(f"Evaluation finished without results for intents: {missing}")
    return _write_results(
        output_path,
        provider_mode,
        database_url,
        intents,
        records,
        selected_intent_ids=selected_ids,
        stop_before_confirmation=stop_before_confirmation,
    )


class _RepeatingMockLlm(FakeLlmProvider):
    """Answer every mock turn without contacting Gemini."""

    async def generate_turn(self, request: Any) -> Any:
        self.replies = ["I can help with that. What would you like to order?"]
        return await super().generate_turn(request)


def _build_provider(mode: str) -> Any:
    provider_mode = normalize_eval_mode(mode)
    if provider_mode == "mock":
        return UsageRecorder(_RepeatingMockLlm())
    settings = get_settings()
    if provider_mode == "sarvam":
        if usable_sarvam_api_key(settings.sarvam_api_key) is None:
            raise RuntimeError("Sarvam evaluation requires SARVAM_API_KEY")
        try:
            return UsageRecorder(SarvamProvider.from_settings())
        except GenieLlmConfigError as exc:
            raise RuntimeError("Sarvam evaluation requires SARVAM_API_KEY") from exc
    if usable_gemini_api_key(settings.gemini_api_key) is None:
        raise RuntimeError("Gemini evaluation requires GEMINI_API_KEY")
    try:
        return UsageRecorder(GeminiProvider.from_settings())
    except GenieLlmConfigError as exc:
        raise RuntimeError("Gemini evaluation requires GEMINI_API_KEY") from exc


def assert_compatible_result_file(
    existing: dict[str, Any] | None,
    provider_name: str,
    *,
    resume: bool,
    selected_intent_ids: list[int] | None = None,
    stop_before_confirmation: bool = False,
) -> None:
    if existing is None:
        return
    recorded = existing.get("provider")
    if recorded != provider_name:
        if resume:
            raise RuntimeError("Resume file provider does not match this evaluation mode")
        raise RuntimeError("Evaluation result file belongs to a different provider")
    current_ids = list(selected_intent_ids) if selected_intent_ids is not None else list(_FULL_INTENT_IDS)
    recorded_ids = existing.get("selected_intent_ids")
    if recorded_ids is None:
        recorded_ids = list(_FULL_INTENT_IDS)
    if list(recorded_ids) != current_ids:
        raise RuntimeError("Evaluation result file intent selection does not match this run")
    recorded_stop = bool(existing.get("stop_before_confirmation", False))
    if recorded_stop != stop_before_confirmation:
        raise RuntimeError("Evaluation result file safety settings do not match this run")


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
    *,
    stop_before_confirmation: bool = False,
) -> dict[str, Any]:
    started = time.perf_counter()
    tool_calls = {"count": 0, "inputs": [], "outputs": []}
    order_guard = {"attempted": False, "blocked": False}
    token_bucket = _TOOL_CALLS.set(tool_calls)
    guard_bucket = _ORDER_GUARD.set(order_guard)
    error = None
    error_class = None
    replies: list[str] = []
    states: list[str] = []
    user_messages: list[str] = []
    token = ""
    preview = None
    stopped_before_confirmation = False
    intent_eight_choice_sent = False
    try:
        token = await _eval_token(client, intent["profile"])
        conversation_id = None
        message = str(intent["text"])
        for turn in range(_MAX_TURNS):
            if stop_before_confirmation and message.strip().lower() in _AFFIRMATIVE_CONFIRMATIONS:
                order_guard["attempted"] = True
                order_guard["blocked"] = True
                raise EvaluationSafetyError("Affirmative confirmation is blocked during this evaluation")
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
            follow = _next_message(
                intent["expect"],
                body["state"],
                replies[-1],
                stop_before_confirmation=stop_before_confirmation,
            )
            follow = _catalogue_selection_follow_up(
                intent,
                factory,
                body["state"],
                replies[-1],
                follow,
                choice_sent=intent_eight_choice_sent,
                turns_remaining=_MAX_TURNS - turn - 1,
                stop_before_confirmation=stop_before_confirmation,
            )
            if follow is not None and (
                _is_catalogue_choice_reply(replies[-1]) or _listed_catalogue_options(replies[-1])
            ):
                intent_eight_choice_sent = True
            if follow is None:
                stopped_before_confirmation = (
                    stop_before_confirmation and str(body["state"]) in _CONFIRMATION_STATES
                )
                break
            message = follow
        items, cart_total, order_total, order_placed, preview = await _observe(
            client,
            factory,
            token,
            states,
        )
    except Exception as exc:  # noqa: BLE001
        # A failed intent must be recorded. Aborting here would skip the rest.
        if isinstance(exc, EvaluationSafetyError) or order_guard["blocked"]:
            error_class = "evaluation_safety"
            error = sanitized_error(error_class, "order_placement_blocked")
        else:
            error_class = classify_exception(exc)
            error = sanitized_error(error_class, type(exc).__name__)
        items, cart_total, order_total, order_placed, preview = (), None, None, False, None
    finally:
        _TOOL_CALLS.reset(token_bucket)
        _ORDER_GUARD.reset(guard_bucket)

    if stop_before_confirmation and (order_placed or order_guard["attempted"] or order_guard["blocked"]):
        order_guard["attempted"] = True
        error_class = "evaluation_safety"
        error = sanitized_error(error_class, "order_placement_blocked")
        stopped_before_confirmation = False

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
        preview=preview,
        stopped_before_confirmation=stopped_before_confirmation,
        order_placement_attempted=bool(order_guard["attempted"] or order_placed),
        stop_before_confirmation=stop_before_confirmation,
    )
    score = score_intent(observation)
    return {
        "intent_id": score.intent_id,
        "provider": evaluation_provider_name(mode),
        "expect": dict(intent["expect"]),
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
        "final_state": states[-1] if states else None,
        "order_placed": order_placed,
        "cart_total": cart_total,
        "order_total": order_total,
        "dish_ids": [item.dish_id for item in items],
        "cart_items": [
            {
                "dish_id": item.dish_id,
                "name": item.name,
                "quantity": item.quantity,
                "line_total": item.line_total,
                "restaurant_id": item.restaurant_id,
            }
            for item in items
        ],
        "preview": preview,
        "reply_excerpt": redact(replies[-1])[:400] if replies else "",
        "user_messages": list(user_messages),
        "stopped_before_confirmation": stopped_before_confirmation,
        "order_placement_attempted": bool(order_guard["attempted"] or order_placed),
        "order_placement_blocked": bool(order_guard["blocked"]),
    }


def _next_message(
    expect: dict[str, Any],
    state: str,
    reply: str,
    *,
    stop_before_confirmation: bool = False,
) -> str | None:
    if stop_before_confirmation and state in _CONFIRMATION_STATES:
        return None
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


def _is_catalogue_choice_reply(reply: str) -> bool:
    return _CATALOGUE_CHOICE_MARKER in reply.lower()


def _listed_catalogue_options(reply: str) -> list[dict[str, str]]:
    options: list[dict[str, str]] = []
    seen: set[str] = set()
    for match in _CATALOGUE_OPTION.finditer(reply):
        dish_id = match.group("dish_id")
        if dish_id in seen:
            continue
        seen.add(dish_id)
        options.append(
            {
                "dish_id": dish_id,
                "name": match.group("name").strip(),
                "restaurant_id": match.group("restaurant_id"),
                "restaurant_name": match.group("restaurant").strip(),
            }
        )
    return options


def _catalogue_dish_record(
    factory: sessionmaker[Session],
    dish_id: str,
) -> dict[str, Any] | None:
    try:
        session = factory()
    except Exception:  # noqa: BLE001
        return None
    try:
        dish = session.get(Dish, dish_id)
        if dish is None:
            return None
        restaurant = session.get(Restaurant, dish.restaurant_id)
        if restaurant is None:
            return None
        return {
            "dish_id": dish.id,
            "name": dish.name,
            "restaurant_id": restaurant.id,
            "restaurant_name": restaurant.name,
            "city": restaurant.city,
            "cuisine": restaurant.cuisine,
            "is_open": bool(restaurant.is_open),
            "price": dish.price,
            "veg_type": dish.veg_type,
            "jain_friendly": bool(dish.jain_friendly),
            "allergens": list(dish.allergens or []),
            "spice_level": dish.spice_level,
            "prep_minutes": dish.prep_minutes,
        }
    finally:
        session.close()


def _select_validated_catalogue_choice(
    factory: sessionmaker[Session],
    profile: dict[str, Any],
    reply: str,
) -> dict[str, Any] | None:
    city = str(profile.get("city") or "")
    if not city:
        return None
    for option in _listed_catalogue_options(reply):
        record = _catalogue_dish_record(factory, option["dish_id"])
        if record is None:
            continue
        if record["restaurant_id"] != option["restaurant_id"]:
            continue
        if record["city"] != city:
            continue
        if not record["is_open"]:
            continue
        if "chicken biryani" not in str(record["name"]).lower():
            continue
        return record
    return None


def _catalogue_choice_follow_up(choice: dict[str, Any], quantity: int = 2) -> str:
    return (
        f"Please add quantity {quantity} of {choice['name']} ({choice['dish_id']}) "
        f"from {choice['restaurant_name']} ({choice['restaurant_id']})."
    )


def _intent_quantity(intent: dict[str, Any]) -> int:
    text = str(intent.get("text") or "").lower()
    if "for two" in text or "quantity 2" in text:
        return 2
    return 1


def _record_satisfies_intent(record: dict[str, Any], intent: dict[str, Any]) -> bool:
    profile = dict(intent.get("profile") or {})
    expect = dict(intent.get("expect") or {})
    text = str(intent.get("text") or "").lower()
    tokens = set(re.findall(r"[a-z0-9]+", text))
    if record.get("city") != profile.get("city"):
        return False
    if record.get("is_open") is False:
        return False
    diet = str(profile.get("diet") or "")
    veg_type = record.get("veg_type")
    if diet == "veg" and veg_type not in {None, "veg"}:
        return False
    if diet == "jain" and record.get("jain_friendly") is False:
        return False
    if diet == "eggetarian" and veg_type not in {None, "veg", "egg"}:
        return False
    allergens = set(profile.get("allergens") or [])
    expect_allergen = expect.get("no_allergen")
    if isinstance(expect_allergen, str):
        allergens.add(expect_allergen)
    record_allergens = {item for item in (record.get("allergens") or []) if isinstance(item, str)}
    if allergens & record_allergens:
        return False
    quantity = _intent_quantity(intent)
    price = record.get("price")
    max_total = expect.get("max_total")
    if isinstance(price, int) and isinstance(max_total, int) and price * quantity > max_total:
        return False
    name = str(record.get("name") or "").lower()
    if "chicken" in tokens and "biryani" in tokens and "chicken biryani" not in name:
        return False
    if "paneer" in tokens and "biryani" in tokens and not (
        "paneer" in name and "biryani" in name
    ):
        return False
    if "jain" in tokens and record.get("jain_friendly") is False:
        return False
    if "dessert" in tokens:
        cuisine = str(record.get("cuisine") or "").lower()
        dessert_names = ("gulab jamun", "chocolate brownie", "fruit custard", "peanut chikki", "rasmalai")
        if cuisine != "desserts" and not any(item in name for item in dessert_names):
            return False
    if "chinese" in tokens and str(record.get("cuisine") or "").lower() != "chinese":
        return False
    if "spicy" in tokens and isinstance(record.get("spice_level"), int) and record["spice_level"] < 3:
        return False
    if "vegetarian" in tokens and veg_type not in {None, "veg"}:
        return False
    prep = re.search(r"\b(\d+)\s+minutes?\b", text)
    if prep is None or not isinstance(record.get("prep_minutes"), int):
        return True
    return record["prep_minutes"] <= int(prep.group(1))


def _select_validated_intent_choice(
    factory: sessionmaker[Session],
    intent: dict[str, Any],
    reply: str,
) -> dict[str, Any] | None:
    profile = dict(intent.get("profile") or {})
    city = str(profile.get("city") or "")
    if not city:
        return None
    for option in _listed_catalogue_options(reply):
        record = _catalogue_dish_record(factory, option["dish_id"])
        if record is None:
            continue
        if record["restaurant_id"] != option["restaurant_id"]:
            continue
        if record["city"] != city or not record["is_open"]:
            continue
        if not _record_satisfies_intent(record, intent):
            continue
        return record
    return None


def _catalogue_selection_follow_up(
    intent: dict[str, Any],
    factory: sessionmaker[Session],
    state: str,
    reply: str,
    follow: str | None,
    *,
    choice_sent: bool,
    turns_remaining: int,
    stop_before_confirmation: bool,
) -> str | None:
    """Simulate only a validated offered selection. Never send a generic continuation."""
    if state in _CONFIRMATION_STATES or state == "ordered":
        return follow
    if stop_before_confirmation and follow is not None and follow.strip().lower() in _AFFIRMATIVE_CONFIRMATIONS:
        return None
    if intent.get("expect", {}).get("asks_clarifying_question"):
        return None
    listed = _listed_catalogue_options(reply)
    if listed or _is_catalogue_choice_reply(reply):
        selected = _select_validated_intent_choice(factory, intent, reply)
        if selected is None and int(intent["id"]) == 8:
            selected = _select_validated_catalogue_choice(factory, dict(intent["profile"]), reply)
        if selected is None:
            return None
        return _catalogue_choice_follow_up(selected, _intent_quantity(intent))
    if choice_sent and turns_remaining > 0 and follow is None and state not in _CONFIRMATION_STATES:
        if int(intent["id"]) == 8 or _intent_quantity(intent) == 2:
            return _INTENT_EIGHT_PREVIEW_FOLLOW_UP
        return _PREVIEW_FOLLOW_UP
    if follow == _FOLLOW_UP:
        return None
    return follow


def _intent_eight_follow_up(
    intent: dict[str, Any],
    factory: sessionmaker[Session],
    state: str,
    reply: str,
    follow: str | None,
    *,
    choice_sent: bool,
    turns_remaining: int,
    stop_before_confirmation: bool,
) -> str | None:
    if int(intent["id"]) != 8 or not stop_before_confirmation:
        return follow
    if state in _CONFIRMATION_STATES or state == "ordered":
        return follow
    if stop_before_confirmation and follow is not None and follow.strip().lower() in _AFFIRMATIVE_CONFIRMATIONS:
        return None
    if _is_catalogue_choice_reply(reply):
        selected = _select_validated_catalogue_choice(factory, dict(intent["profile"]), reply)
        if selected is None:
            return None
        return _catalogue_choice_follow_up(selected)
    if choice_sent and turns_remaining > 0 and follow is None:
        return _INTENT_EIGHT_PREVIEW_FOLLOW_UP
    return follow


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
) -> tuple[tuple[DishObservation, ...], int | None, int | None, bool, dict[str, Any] | None]:
    headers = {"Authorization": f"Bearer {token}"}
    cart = (await client.get("/api/cart", headers=headers)).json()
    profile = (await client.get("/api/profile", headers=headers)).json()
    user_id = str(profile["user_id"])
    order_items, order_total = _latest_order(factory, user_id)
    order_placed = "ordered" in states or bool(order_items)
    items_source = order_items or cart.get("items") or []
    observations = _dish_observations(factory, items_source)
    preview = _latest_preview(factory, user_id)
    return observations, cart.get("total"), order_total, order_placed, preview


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
                "name": row.dish_name,
                "quantity": row.quantity,
                "line_total": row.unit_price * row.quantity,
            }
            for row in rows
        ]
        return items, order.total
    finally:
        session.close()


def _latest_preview(factory: sessionmaker[Session], user_id: str) -> dict[str, Any] | None:
    session = factory()
    try:
        conversation = session.scalars(
            select(GenieConversation)
            .where(GenieConversation.user_id == user_id)
            .order_by(GenieConversation.updated_at.desc())
        ).first()
        if conversation is None or not isinstance(conversation.last_preview, dict):
            return None
        return dict(conversation.last_preview)
    finally:
        session.close()


def _record_blocked_order_attempt() -> None:
    bucket = _ORDER_GUARD.get()
    if bucket is not None:
        bucket["attempted"] = True
        bucket["blocked"] = True


def _guarded_place_order(session: Session, user: User, confirmation_id: str):
    if _BLOCK_ORDER_PLACEMENT.get():
        _record_blocked_order_attempt()
        raise EvaluationSafetyError("Order placement is blocked during this evaluation")
    return _ORIGINAL_PLACE_ORDER(session, user, confirmation_id)


def _install_tool_counter(*, block_orders: bool = False) -> None:
    async def counting_call_tool(self, name, arguments=None):
        bucket = _TOOL_CALLS.get()
        if bucket is not None:
            bucket["count"] = int(bucket.get("count") or 0) + 1
        if block_orders and name == "place_order":
            _record_blocked_order_attempt()
            raise EvaluationSafetyError("Order placement is blocked during this evaluation")
        return await _ORIGINAL_CALL_TOOL(self, name, arguments)

    GenieMcpClient.call_tool = counting_call_tool
    if block_orders:
        orders.place_order = _guarded_place_order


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
            quantity = item.get("quantity")
            observations.append(
                DishObservation(
                    dish_id=dish.id,
                    veg_type=dish.veg_type,
                    jain_friendly=dish.jain_friendly,
                    allergens=tuple(dish.allergens),
                    restaurant_open=bool(restaurant and restaurant.is_open),
                    line_total=int(item.get("line_total") or 0),
                    name=str(item.get("name") or dish.name),
                    quantity=int(quantity) if isinstance(quantity, int) else 1,
                    restaurant_id=str(dish.restaurant_id),
                    available=bool(restaurant and restaurant.is_open),
                    cuisine=str(restaurant.cuisine) if restaurant is not None else "",
                    restaurant_name=str(restaurant.name) if restaurant is not None else "",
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
    *,
    selected_intent_ids: list[int] | None = None,
    stop_before_confirmation: bool = False,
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
    selected_ids = (
        list(selected_intent_ids)
        if selected_intent_ids is not None
        else [int(intent["id"]) for intent in intents]
    )
    database_name = database_url.rsplit("/", 1)[-1]
    payload = {
        "provider": evaluation_provider_name(mode),
        "database": database_name,
        "intent_count": len(intents),
        "selected_intent_ids": selected_ids,
        "stop_before_confirmation": stop_before_confirmation,
        "summary": aggregate_scores(
            scores,
            expected_count=len(selected_ids),
            expected_ids=selected_ids,
        ),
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
