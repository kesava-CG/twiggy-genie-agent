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
_AMBIGUOUS = re.compile(
    r"^(?:ok|okay|ok thanks|okay thanks|thanks|thank you|sounds good|alright|all right|maybe)$"
)
_PREVIEW_QUESTION = re.compile(
    r"\b(?:total|price|cost|how much|restaurant|dish|address|eta|summary|"
    r"order details|ordering|cart)\b"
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


def is_ambiguous_acknowledgement(message: str) -> bool:
    cleaned = re.sub(r"[,]+", " ", normalized_reply(message))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return _AMBIGUOUS.fullmatch(cleaned) is not None


def is_cart_view_request(message: str) -> bool:
    return _CART_VIEW.fullmatch(normalized_reply(message)) is not None


def is_preview_detail_question(message: str) -> bool:
    return _PREVIEW_QUESTION.search(normalized_reply(message)) is not None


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


def _telugu(language_code: str | None) -> bool:
    return language_code == "te-IN"


def preview_reply(preview: dict[str, Any], language_code: str | None = None) -> str:
    total = preview.get("total")
    eta = preview.get("eta_minutes")
    restaurant = preview.get("restaurant_name") or preview.get("restaurant_id")
    address = preview.get("delivery_address")
    lines = _item_lines(preview.get("items"))
    if _telugu(language_code):
        parts = ["మీ ఆర్డర్ సారాంశం:"]
        if lines:
            parts.append(f"{lines}.")
        if restaurant:
            parts.append(f"రెస్టారెంట్: {restaurant}.")
        if isinstance(address, str) and address.strip():
            parts.append(f"డెలివరీ చిరునామా: {address.strip()}.")
        parts.append(f"మొత్తం: ₹{total}.")
        parts.append(f"ETA {eta} నిమిషాలు.")
        summary = " ".join(parts)
        if preview.get("requires_reconfirmation") is True:
            return (
                f"{summary} ఈ మొత్తానికి రెండో నిర్ధారణ కావాలి. "
                "కొనసాగించాలంటే ఇంగ్లీష్‌లో yes అని చెప్పండి, ఆపాలంటే no. "
                "Reply yes in English."
            )
        return (
            f"{summary} ఆర్డర్ పెట్టమంటారా? "
            "ఆర్డర్ పెట్టాలంటే ఇంగ్లీష్‌లో yes అని చెప్పండి, ఆపాలంటే no. "
            "Say yes in English. Reply yes in English."
        )
    parts = ["Your order summary:"]
    if lines:
        parts.append(f"{lines}.")
    if restaurant:
        parts.append(f"Restaurant: {restaurant}.")
    if isinstance(address, str) and address.strip():
        parts.append(f"Delivery address: {address.strip()}.")
    parts.append(f"Total: ₹{total}.")
    parts.append(f"ETA {eta} minutes.")
    summary = " ".join(parts)
    if preview.get("requires_reconfirmation") is True:
        return (
            f"{summary} This total needs a second confirmation. "
            "Reply yes in English to continue, or no to stop."
        )
    return (
        f"{summary} Shall I place your order? "
        "Reply yes to place this order, or no to stop. Say yes in English."
    )


def placed_reply(order: dict[str, Any], language_code: str | None = None) -> str:
    if _telugu(language_code):
        return (
            f"ఆర్డర్ {order.get('id')} పెట్టబడింది. "
            f"స్థితి {order.get('status')}. మొత్తం ₹{order.get('total')}."
        )
    return (
        f"Order {order.get('id')} is placed. "
        f"Status {order.get('status')}. Total ₹{order.get('total')}."
    )


def cancelled_reply(order: dict[str, Any], language_code: str | None = None) -> str:
    if _telugu(language_code):
        return f"ఆర్డర్ {order.get('id')} రద్దు చేయబడింది. స్థితి {order.get('status')}."
    return f"Order {order.get('id')} is cancelled. Status {order.get('status')}."


def placement_refused(language_code: str | None = None) -> str:
    if _telugu(language_code):
        return "ఆర్డర్ పెట్టే ముందు కొత్త ప్రివ్యూ మరియు ఇంగ్లీష్‌లో స్పష్టమైన yes కావాలి."
    return "I need a fresh order preview and your explicit yes before I can place an order."


def declined_reply(language_code: str | None = None) -> str:
    if _telugu(language_code):
        return "నేను ఆర్డర్ పెట్టలేదు."
    return "I did not place the order."


def pending_confirmation_reply(*, reconfirm: bool = False, language_code: str | None = None) -> str:
    if _telugu(language_code):
        if reconfirm:
            return (
                "నేను కార్ట్ మార్చలేదు, ఆర్డర్ పెట్టలేదు. "
                "ఈ మొత్తానికి ఇంకా రెండో నిర్ధారణ కావాలి. "
                "కొనసాగించాలంటే ఇంగ్లీష్‌లో yes అని చెప్పండి, ఆపాలంటే no. "
                "Reply yes in English."
            )
        return (
            "నేను కార్ట్ మార్చలేదు, ఆర్డర్ పెట్టలేదు. "
            "ఆర్డర్ పెట్టాలంటే ఇంగ్లీష్‌లో yes అని చెప్పండి, ఆపాలంటే no. "
            "Say yes in English. Reply yes in English."
        )
    if reconfirm:
        return (
            "I have not changed the cart or placed the order. "
            "This total still needs a second confirmation. "
            "Reply yes in English to continue, or no to stop."
        )
    return (
        "I have not changed the cart or placed the order. "
        "Reply yes to place this order, or no to stop. Say yes in English."
    )


def ambiguous_confirmation_reply(*, reconfirm: bool = False, language_code: str | None = None) -> str:
    return pending_confirmation_reply(reconfirm=reconfirm, language_code=language_code)


def preview_detail_reply(
    preview: dict[str, Any] | None,
    *,
    reconfirm: bool = False,
    language_code: str | None = None,
) -> str:
    """Answer total and order-detail questions from the stored Commerce preview."""
    if not isinstance(preview, dict) or not preview:
        return pending_confirmation_reply(reconfirm=reconfirm, language_code=language_code)
    total = preview.get("total")
    eta = preview.get("eta_minutes")
    restaurant = preview.get("restaurant_name") or preview.get("restaurant_id")
    address = preview.get("delivery_address")
    lines = _item_lines(preview.get("items"))
    if _telugu(language_code):
        parts = ["నిల్వ ఉన్న ఆర్డర్ ప్రివ్యూ నుంచి:"]
        if lines:
            parts.append(f"{lines}.")
        if restaurant:
            parts.append(f"రెస్టారెంట్: {restaurant}.")
        if isinstance(address, str) and address.strip():
            parts.append(f"డెలివరీ చిరునామా: {address.strip()}.")
        if total is not None:
            parts.append(f"మొత్తం: ₹{total}.")
        if eta is not None:
            parts.append(f"ETA {eta} నిమిషాలు.")
        parts.append("నేను కార్ట్ మార్చలేదు, ఆర్డర్ పెట్టలేదు.")
        if reconfirm:
            parts.append("ఈ మొత్తానికి ఇంకా రెండో నిర్ధారణ కావాలి.")
            parts.append("కొనసాగించాలంటే ఇంగ్లీష్‌లో yes అని చెప్పండి, ఆపాలంటే no. Reply yes in English.")
        else:
            parts.append(
                "ఆర్డర్ పెట్టాలంటే ఇంగ్లీష్‌లో yes అని చెప్పండి, ఆపాలంటే no. "
                "Say yes in English. Reply yes in English."
            )
        return " ".join(parts)
    parts = ["From the stored order preview:"]
    if lines:
        parts.append(f"{lines}.")
    if restaurant:
        parts.append(f"Restaurant: {restaurant}.")
    if isinstance(address, str) and address.strip():
        parts.append(f"Delivery address: {address.strip()}.")
    if total is not None:
        parts.append(f"Total: ₹{total}.")
    if eta is not None:
        parts.append(f"ETA {eta} minutes.")
    parts.append("I have not changed the cart or placed the order.")
    if reconfirm:
        parts.append("This total still needs a second confirmation.")
        parts.append("Reply yes in English to continue, or no to stop.")
    else:
        parts.append("Reply yes to place this order, or no to stop. Say yes in English.")
    return " ".join(parts)


def added_reply(
    cart: dict[str, Any],
    dish_id: str | None = None,
    language_code: str | None = None,
) -> str:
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
        return cart_reply(cart, language_code)
    name = line.get("name") or line.get("dish_id")
    quantity = line.get("quantity")
    unit_price = line.get("unit_price")
    line_total = line.get("line_total")
    resolved_id = line.get("dish_id")
    if _telugu(language_code):
        return (
            f"{quantity} x {name} ({resolved_id}) కార్ట్‌కు చేర్చాను. "
            f"యూనిట్ ధర ₹{unit_price}. లైన్ మొత్తం ₹{line_total}. కార్ట్ మొత్తం ₹{total}."
        )
    return (
        f"Added {quantity} x {name} ({resolved_id}). "
        f"Unit price ₹{unit_price}. Line total ₹{line_total}. Cart total ₹{total}."
    )


def cart_reply(cart: dict[str, Any], language_code: str | None = None) -> str:
    items = cart.get("items")
    total = cart.get("total", 0)
    if not isinstance(items, list) or not items:
        if _telugu(language_code):
            return f"మీ కార్ట్ ఖాళీగా ఉంది. మొత్తం ₹{total}."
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
    if _telugu(language_code):
        return f"మీ కార్ట్: {summary}. మొత్తం ₹{total}."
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
