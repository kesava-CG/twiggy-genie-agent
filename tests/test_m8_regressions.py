"""M8 regression coverage for cart truth, INR formatting and conversation ownership."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from itertools import count
from typing import Any

from sqlalchemy import text

from backend.app.genie.currency import normalize_inr_amounts
from backend.app.genie.fake_llm import FakeLlmProvider
from backend.app.genie.llm_tools import LlmTurnRequest, LlmTurnResult, ToolProposal
from backend.app.genie.ordering import cart_reply, declined_reply

_KEY_COUNTER = count(1)
_DOLLAR_AMOUNT = re.compile(r"\$\s*\d")
_STALE_DECLINE = (
    "Understood — the order has not been placed. "
    "Your cart still has 1 x Mysore Masala Dosa (D0001) from Chaat Hub 1 for ₹343."
)
_STALE_CART = "Your cart: D0001 Mysore Masala Dosa, quantity 1, total ₹343."


def _register(client, email: str, **overrides):
    body = {
        "email": email,
        "password": "correct-horse",
        "diet": "veg",
        "allergens": [],
        "city": "Bengaluru",
        "budget": 5000,
        "address": "12 MG Road",
        "lat": 12.9716,
        "lng": 77.5946,
    }
    body.update(overrides)
    response = client.post("/api/auth/register", json=body)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _chat(client, headers, message: str, conversation_id: str | None = None):
    payload = {"message": message}
    if conversation_id is not None:
        payload["conversation_id"] = conversation_id
    request_headers = dict(headers)
    request_headers["Idempotency-Key"] = f"m8-key-{next(_KEY_COUNTER):04d}"
    return client.post("/api/genie/chat", headers=request_headers, json=payload)


def _use_llm(client, llm: FakeLlmProvider) -> None:
    client.app.state.genie_llm = llm


def _reply(response) -> str:
    assert response.status_code == 200, response.text
    return response.json()["messages"][-1]["content"]


def _cart_items(client, headers) -> list[dict[str, Any]]:
    response = client.get("/api/cart", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _order_ids(client, headers) -> list[str]:
    response = client.get("/api/orders", headers=headers)
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()]


def _checkout_place(client, headers) -> str:
    preview = client.post("/api/orders/preview", headers=headers, json={})
    assert preview.status_code == 200, preview.text
    confirmation_id = preview.json()["confirmation_id"]
    assert confirmation_id
    placed = client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": confirmation_id},
    )
    assert placed.status_code == 200, placed.text
    return placed.json()["id"]


def _cart_from_tool_response(response: dict[str, Any]) -> dict[str, Any] | None:
    data = response.get("data")
    if isinstance(data, dict) and "items" in data:
        return data
    return None


class _StaleCartLlm(FakeLlmProvider):
    """Answer from conversation history unless a fresh view_cart result is present."""

    async def generate_turn(self, request: LlmTurnRequest) -> LlmTurnResult:
        self.turn_requests.append(request)
        for item in request.function_responses:
            if item.name != "view_cart":
                continue
            cart = _cart_from_tool_response(item.response)
            if cart is None:
                continue
            if cart.get("items"):
                text = "Your cart still has items."
            else:
                text = "Your cart is empty. Total ₹0."
            return LlmTurnResult(
                kind="text",
                text=text,
                model="fake-llm",
                finish_reason="STOP",
            )
        latest = request.messages[-1].content.lower() if request.messages else ""
        if "do not place" in latest:
            text = _STALE_DECLINE
        elif "show my cart" in latest:
            text = _STALE_CART
        else:
            text = "Fake Genie reply"
        return LlmTurnResult(
            kind="text",
            text=text,
            model="fake-llm",
            finish_reason="STOP",
        )


def _assert_no_dollar_amount(text: str) -> None:
    assert _DOLLAR_AMOUNT.search(text) is None, text
    assert "$0" not in text


def test_checkout_placement_keeps_genie_cart_answers_authoritative(client):
    headers = _register(client, "m8-cart-truth@example.com")
    _use_llm(
        client,
        FakeLlmProvider(
            turns=[
                (ToolProposal(name="add_to_cart", arguments={"dish_id": "D0001", "quantity": 1}),),
                "Added 1 Mysore Masala Dosa. Cart total ₹343.",
            ]
        ),
    )
    added = _chat(client, headers, "Add 1 Mysore Masala Dosa D0001 to the cart.")
    conversation_id = added.json()["conversation_id"]
    assert _cart_items(client, headers)

    _use_llm(
        client,
        FakeLlmProvider(turns=[(ToolProposal(name="preview_order", arguments={}),)]),
    )
    preview = _chat(client, headers, "Preview my cart.", conversation_id)
    assert preview.json()["state"] == "awaiting_confirmation"

    order_id = _checkout_place(client, headers)
    assert _cart_items(client, headers) == []
    assert _order_ids(client, headers) == [order_id]

    _use_llm(client, _StaleCartLlm())
    declined = _chat(
        client,
        headers,
        "No, do not place the order.",
        conversation_id,
    )
    decline_reply = _reply(declined)
    assert "Mysore Masala Dosa" not in decline_reply
    assert "still has" not in decline_reply.lower()
    assert decline_reply != declined_reply()
    assert "did not place" not in decline_reply.lower()
    assert "is placed" in decline_reply.lower()
    assert _order_ids(client, headers) == [order_id]
    assert declined.json()["state"] == "ordered"

    shown = _chat(client, headers, "Show my cart.", conversation_id)
    cart_reply = _reply(shown)
    assert "empty" in cart_reply.lower()
    assert "Mysore Masala Dosa" not in cart_reply
    assert _cart_items(client, headers) == []

    confirmed = _chat(client, headers, "yes", conversation_id)
    assert confirmed.status_code == 200, confirmed.text
    assert _order_ids(client, headers) == [order_id]
    assert _cart_items(client, headers) == []


def test_natural_decline_before_placement_does_not_create_an_order(client):
    headers = _register(client, "m8-natural-decline@example.com")
    client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0001", "quantity": 1},
    )
    _use_llm(
        client,
        FakeLlmProvider(turns=[(ToolProposal(name="preview_order", arguments={}),)]),
    )
    preview = _chat(client, headers, "Preview my cart.")
    conversation_id = preview.json()["conversation_id"]
    assert preview.json()["state"] == "awaiting_confirmation"

    declined = _chat(client, headers, "No, do not place the order.", conversation_id)
    assert _reply(declined) == declined_reply()
    assert _order_ids(client, headers) == []
    assert _cart_items(client, headers)

    later_yes = _chat(client, headers, "yes", conversation_id)
    assert later_yes.status_code == 200, later_yes.text
    assert _order_ids(client, headers) == []
    assert _cart_items(client, headers)


def test_checkout_without_genie_preview_does_not_leave_stale_cart_claims(client):
    headers = _register(client, "m8-checkout-no-preview@example.com")
    _use_llm(
        client,
        FakeLlmProvider(
            turns=[
                (ToolProposal(name="add_to_cart", arguments={"dish_id": "D0001", "quantity": 1}),),
                "Added 1 Mysore Masala Dosa. Cart total ₹343.",
            ]
        ),
    )
    added = _chat(client, headers, "Add 1 Mysore Masala Dosa D0001 to the cart.")
    conversation_id = added.json()["conversation_id"]
    order_id = _checkout_place(client, headers)
    assert _cart_items(client, headers) == []

    _use_llm(client, _StaleCartLlm())
    declined = _chat(
        client,
        headers,
        "No, do not place the order.",
        conversation_id,
    )
    decline_reply = _reply(declined)
    assert "remains" not in decline_reply.lower()
    assert "still has" not in decline_reply.lower()
    assert "haven't placed" not in decline_reply.lower()
    assert "did not place" not in decline_reply.lower()
    assert _order_ids(client, headers) == [order_id]

    shown = _chat(client, headers, "Show my cart.", conversation_id)
    cart_reply = _reply(shown)
    assert "empty" in cart_reply.lower()
    assert "Mysore Masala Dosa" not in cart_reply


def test_checkout_placement_does_not_change_another_users_conversation(client):
    owner = _register(client, "m8-checkout-owner@example.com")
    stranger = _register(client, "m8-checkout-stranger@example.com")
    client.post("/api/cart/items", headers=owner, json={"dish_id": "D0001", "quantity": 1})
    client.post("/api/cart/items", headers=stranger, json={"dish_id": "D0001", "quantity": 1})
    _use_llm(client, FakeLlmProvider(turns=[(ToolProposal(name="preview_order", arguments={}),)]))
    owner_preview = _chat(client, owner, "Preview my cart.")
    _use_llm(client, FakeLlmProvider(turns=[(ToolProposal(name="preview_order", arguments={}),)]))
    stranger_preview = _chat(client, stranger, "Preview my cart.")
    stranger_id = stranger_preview.json()["conversation_id"]

    _checkout_place(client, owner)

    owner_state = client.app.state.genie_store.snapshot(owner_preview.json()["conversation_id"])
    stranger_state = client.app.state.genie_store.snapshot(stranger_id)
    assert owner_state is not None
    assert owner_state.state == "ordered"
    assert owner_state.confirmation_id is None
    assert owner_state.last_order_id
    assert stranger_state is not None
    assert stranger_state.state == "awaiting_confirmation"
    assert stranger_state.confirmation_id
    assert stranger_state.last_order_id is None


def test_genuine_decline_before_placement_does_not_create_an_order(client):
    headers = _register(client, "m8-genuine-decline@example.com")
    client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0001", "quantity": 1},
    )
    _use_llm(
        client,
        FakeLlmProvider(turns=[(ToolProposal(name="preview_order", arguments={}),)]),
    )
    preview = _chat(client, headers, "Preview my cart.")
    conversation_id = preview.json()["conversation_id"]
    assert preview.json()["state"] == "awaiting_confirmation"

    declined = _chat(client, headers, "no", conversation_id)
    assert _reply(declined) == declined_reply()
    assert _order_ids(client, headers) == []
    assert _cart_items(client, headers)

    later_yes = _chat(client, headers, "yes", conversation_id)
    assert later_yes.status_code == 200, later_yes.text
    assert _order_ids(client, headers) == []
    assert _cart_items(client, headers)


def test_normalize_inr_amounts_rewrites_dollar_totals_only():
    assert normalize_inr_amounts("total is $0") == "total is ₹0"
    assert normalize_inr_amounts("The dosa costs $343.") == "The dosa costs ₹343."
    assert normalize_inr_amounts("Cart total ₹343.") == "Cart total ₹343."
    assert normalize_inr_amounts("Use the $variable token") == "Use the $variable token"
    assert normalize_inr_amounts("The fee is $12.50 today.") == "The fee is ₹12.50 today."
    assert normalize_inr_amounts("Already ₹12.50") == "Already ₹12.50"
    assert normalize_inr_amounts("priced at 343") == "priced at 343"
    assert (
        normalize_inr_amounts("1 x D0001 from R001, ETA 30 minutes")
        == "1 x D0001 from R001, ETA 30 minutes"
    )
    assert cart_reply({"items": [], "total": 0}) == "Your cart is empty. Total ₹0."


def test_add_to_cart_reply_uses_commerce_rupee_amounts(client):
    headers = _register(client, "m8-add-inr@example.com")
    _use_llm(
        client,
        FakeLlmProvider(
            turns=[
                (ToolProposal(name="add_to_cart", arguments={"dish_id": "D0001", "quantity": 1}),),
                (
                    "Done! I've added 1x Mysore Masala Dosa (D0001) to your cart. "
                    "It's priced at 343, so your cart total is now 343."
                ),
            ]
        ),
    )
    added = _chat(client, headers, "Add 1 Mysore Masala Dosa D0001 to my cart.")
    reply = _reply(added)
    cart = client.get("/api/cart", headers=headers)
    assert cart.status_code == 200, cart.text
    body = cart.json()
    assert body["items"][0]["dish_id"] == "D0001"
    assert body["items"][0]["unit_price"] == 343
    assert body["total"] == 343
    assert "₹343" in reply
    assert "₹0" not in reply
    assert "priced at 343" not in reply
    assert "total is now 343" not in reply
    assert "D0001" in reply
    assert "1" in reply
    _assert_no_dollar_amount(reply)

    preview = client.post("/api/orders/preview", headers=headers, json={})
    assert preview.status_code == 200, preview.text
    assert preview.json()["total"] == body["total"]
    placed = client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": preview.json()["confirmation_id"]},
    )
    assert placed.status_code == 200, placed.text
    assert placed.json()["total"] == 343
    assert f"₹{placed.json()['total']}" == "₹343"


def test_genie_replies_use_rupees_instead_of_dollar_amounts(client):
    headers = _register(client, "m8-inr@example.com")
    client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0001", "quantity": 1},
    )
    _use_llm(
        client,
        FakeLlmProvider(turns=[(ToolProposal(name="preview_order", arguments={}),)]),
    )
    preview = _chat(client, headers, "Preview my cart.")
    preview_reply = _reply(preview)
    assert "₹" in preview_reply
    _assert_no_dollar_amount(preview_reply)

    _use_llm(
        client,
        FakeLlmProvider(
            turns=[
                (ToolProposal(name="view_cart", arguments={}),),
                "The cart total is $343.",
            ]
        ),
    )
    priced = _chat(
        client,
        headers,
        "Summarize the current total.",
        preview.json()["conversation_id"],
    )
    priced_reply = _reply(priced)
    _assert_no_dollar_amount(priced_reply)
    assert "₹343" in priced_reply

    _use_llm(
        client,
        FakeLlmProvider(
            turns=[
                (ToolProposal(name="view_cart", arguments={}),),
                "The dosa costs $343.",
            ]
        ),
    )
    repeated = _chat(client, headers, "What does it cost?", preview.json()["conversation_id"])
    repeated_reply = _reply(repeated)
    _assert_no_dollar_amount(repeated_reply)
    assert "₹343" in repeated_reply

    _use_llm(
        client,
        FakeLlmProvider(
            turns=[
                (ToolProposal(name="view_cart", arguments={}),),
                "The cart total is already ₹343.",
            ]
        ),
    )
    rupees = _chat(client, headers, "Repeat the rupee total.", preview.json()["conversation_id"])
    rupee_reply = _reply(rupees)
    _assert_no_dollar_amount(rupee_reply)
    assert "₹343" in rupee_reply


def test_conversation_history_can_be_read_by_the_owner(client, engine):
    owner = _register(client, "m8-history-owner@example.com")
    stranger = _register(client, "m8-history-stranger@example.com")
    _use_llm(client, FakeLlmProvider(replies=["First reply", "Second reply"]))
    first = _chat(client, owner, "Find vegetarian restaurants in Bengaluru.")
    conversation_id = first.json()["conversation_id"]
    second = _chat(client, owner, "Show the menu for Chaat Hub 1.", conversation_id)
    assert second.status_code == 200, second.text

    missing_auth = client.get(f"/api/genie/conversations/{conversation_id}")
    assert missing_auth.status_code == 401

    restored = client.get(f"/api/genie/conversations/{conversation_id}", headers=owner)
    assert restored.status_code == 200, restored.text
    body = restored.json()
    assert body["conversation_id"] == conversation_id
    assert [item["content"] for item in body["messages"]] == [
        "Find vegetarian restaurants in Bengaluru.",
        "First reply",
        "Show the menu for Chaat Hub 1.",
        "Second reply",
    ]

    stolen = client.get(f"/api/genie/conversations/{conversation_id}", headers=stranger)
    assert stolen.status_code == 404
    assert stolen.json()["detail"] == "Conversation not found"
    assert "Find vegetarian restaurants" not in stolen.text

    unknown = client.get("/api/genie/conversations/missingconversationid12", headers=owner)
    assert unknown.status_code == 404
    assert unknown.json()["detail"] == "Conversation not found"

    store = client.app.state.genie_store
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE genie_conversations SET expires_at = :expires_at WHERE id = :conversation_id"
            ),
            {
                "expires_at": datetime.now(UTC) - timedelta(seconds=1),
                "conversation_id": conversation_id,
            },
        )
    expired = client.get(f"/api/genie/conversations/{conversation_id}", headers=owner)
    assert expired.status_code == 404
    assert expired.json()["detail"] == "Conversation not found"
    assert store.snapshot(conversation_id) is None


def test_conversation_history_stays_with_the_owner(client):
    owner = _register(client, "m8-owner@example.com")
    stranger = _register(client, "m8-stranger@example.com")
    _use_llm(client, FakeLlmProvider(replies=["First reply", "Second reply", "Third reply"]))
    first = _chat(client, owner, "Find vegetarian restaurants in Bengaluru.")
    conversation_id = first.json()["conversation_id"]
    second = _chat(client, owner, "Show the menu for Chaat Hub 1.", conversation_id)
    assert second.status_code == 200, second.text
    assert [item["content"] for item in second.json()["messages"]] == [
        "Find vegetarian restaurants in Bengaluru.",
        "First reply",
        "Show the menu for Chaat Hub 1.",
        "Second reply",
    ]

    stolen = _chat(client, stranger, "Show my cart.", conversation_id)
    assert stolen.status_code == 404
    assert stolen.json()["detail"] == "Conversation not found"
    assert "Find vegetarian restaurants" not in stolen.text

    owner_again = _chat(client, owner, "Show my cart.", conversation_id)
    assert owner_again.status_code == 200, owner_again.text
    assert owner_again.json()["conversation_id"] == conversation_id
    contents = [item["content"] for item in owner_again.json()["messages"]]
    assert "Find vegetarian restaurants in Bengaluru." in contents
    assert "Show the menu for Chaat Hub 1." in contents
