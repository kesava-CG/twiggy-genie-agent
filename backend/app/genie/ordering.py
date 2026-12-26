"""Server-side order confirmation, placement checks and user replies."""

from __future__ import annotations

import re
from typing import Any

from backend.app.genie.memory import Conversation

ORDER_STATES = frozenset({"awaiting_confirmation", "awaiting_reconfirmation", "ordered"})
_YES = re.compile(r"^(yes|yes please|confirm|i confirm|place the order|place my order|go ahead)$")
_NO = re.compile(
    r"^(?:"
    r"no|no thanks|do not place|don't place|stop|cancel|"
    r"do not place the order|don't place the order|"
    r"no do not place(?: the order)?|no don't place(?: the order)?"
    r")$"
)
_CART_VIEW = re.compile(
    r"^(?:(?:show|view)(?: me)?(?: my| the)? cart|what(?:'s| is) in my cart|my cart)$"
)
_CONFIRMATION_ID = re.compile(r"^[A-Za-z0-9_-]{1,36}$")


def normalized_reply(message: str) -> str:
    cleaned = re.sub(r"[.!?]+$", "", message.strip().lower())
    return re.sub(r"\s+", " ", cleaned)


def is_explicit_yes(message: str) -> bool:
    return _YES.fullmatch(normalized_reply(message)) is not None


def is_explicit_no(message: str) -> bool:
    cleaned = re.sub(r"[,]+", " ", normalized_reply(message))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return _NO.fullmatch(cleaned) is not None


def is_cart_view_request(message: str) -> bool:
    return _CART_VIEW.fullmatch(normalized_reply(message)) is not None


def latest_user_message(conversation: Conversation) -> str:
    for message in reversed(conversation.messages):
        if message.role == "user":
            return message.content
    return ""


def confirmation_prompt_was_asked(conversation: Conversation) -> bool:
    """True when the current user message follows a server confirmation ask."""
    if len(conversation.messages) < 2:
        return False
    previous = conversation.messages[-2]
    current = conversation.messages[-1]
    if previous.role != "assistant" or current.role != "user":
        return False
    text = previous.content.lower()
    return "reply yes" in text


def valid_confirmation_id(value: object) -> str | None:
    if isinstance(value, str) and _CONFIRMATION_ID.fullmatch(value):
        return value
    return None


def tool_data(payload: dict[str, Any]) -> dict[str, Any]:
    data = payload.get("data")
    return data if isinstance(data, dict) else {}


def tool_failed(payload: dict[str, Any]) -> bool:
    data = tool_data(payload)
    return "error" in data or payload.get("is_error") is True


def clear_confirmation(conversation: Conversation) -> None:
    conversation.confirmation_id = None
    conversation.last_preview = None
    conversation.reconfirmation_required = False
    if conversation.state in {"awaiting_confirmation", "awaiting_reconfirmation"}:
        conversation.state = "collecting"


def remember_preview(
    conversation: Conversation,
    preview: dict[str, Any],
    confirmation_id: str | None,
) -> None:
    conversation.last_preview = {
        key: value for key, value in preview.items() if key != "confirmation_id"
    }
    if preview.get("requires_reconfirmation") is True:
        conversation.confirmation_id = None
        conversation.reconfirmation_required = True
        conversation.state = "awaiting_reconfirmation"
        return
    stored = valid_confirmation_id(confirmation_id)
    if stored is None:
        clear_confirmation(conversation)
        return
    conversation.confirmation_id = stored
    conversation.reconfirmation_required = False
    conversation.state = "awaiting_confirmation"


def preview_reply(preview: dict[str, Any]) -> str:
    total = preview.get("total")
    eta = preview.get("eta_minutes")
    lines = _item_lines(preview.get("items"))
    summary = f"Order preview total ₹{total}. ETA {eta} minutes."
    if lines:
        summary = f"{summary} {lines}"
    if preview.get("requires_reconfirmation") is True:
        return (
            f"{summary} This total needs a second confirmation. "
            "Reply yes to continue, or no to stop."
        )
    return f"{summary} Reply yes to place this order, or no to stop."


def placed_reply(order: dict[str, Any]) -> str:
    return (
        f"Order {order.get('id')} is placed. "
        f"Status {order.get('status')}. Total ₹{order.get('total')}."
    )


def cancelled_reply(order: dict[str, Any]) -> str:
    return f"Order {order.get('id')} is cancelled. Status {order.get('status')}."


def placement_refused() -> str:
    return "I need a fresh order preview and your explicit yes before I can place an order."


def declined_reply() -> str:
    return "I did not place the order."


def added_reply(cart: dict[str, Any], dish_id: str | None = None) -> str:
    """Describe a successful cart add from Commerce prices, not model wording."""
    items = cart.get("items")
    total = cart.get("total", 0)
    line = None
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            if dish_id is None or item.get("dish_id") == dish_id:
                line = item
                if dish_id is not None:
                    break
    if line is None:
        return cart_reply(cart)
    name = line.get("name") or line.get("dish_id")
    quantity = line.get("quantity")
    unit_price = line.get("unit_price")
    line_total = line.get("line_total")
    resolved_id = line.get("dish_id")
    return (
        f"Added {quantity} x {name} ({resolved_id}). "
        f"Unit price ₹{unit_price}. Line total ₹{line_total}. Cart total ₹{total}."
    )


def cart_reply(cart: dict[str, Any]) -> str:
    items = cart.get("items")
    total = cart.get("total", 0)
    if not isinstance(items, list) or not items:
        return f"Your cart is empty. Total ₹{total}."
    parts: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("dish_id")
        dish_id = item.get("dish_id")
        quantity = item.get("quantity")
        if dish_id:
            parts.append(f"{quantity} x {name} ({dish_id})")
        else:
            parts.append(f"{quantity} x {name}")
    summary = ", ".join(parts) if parts else "no items"
    return f"Your cart: {summary}. Total ₹{total}."


def _item_lines(items: object) -> str:
    if not isinstance(items, list):
        return ""
    parts: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("dish_id")
        quantity = item.get("quantity")
        parts.append(f"{quantity} x {name}")
    return ", ".join(parts)
