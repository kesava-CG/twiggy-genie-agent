"""Safe Genie preview, confirmation, placement and cancellation."""

from itertools import count

from backend.app.genie.fake_llm import FakeLlmProvider
from backend.app.genie.llm_tools import ToolProposal
from backend.app.genie.mcp_client import GenieMcpClient
from backend.app.genie.ordering import placement_refused

_KEY_COUNTER = count(1)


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


def _chat(client, headers, message: str, idempotency_key: str | None = None, conversation_id=None):
    payload = {"message": message}
    if conversation_id is not None:
        payload["conversation_id"] = conversation_id
    request_headers = dict(headers)
    request_headers["Idempotency-Key"] = idempotency_key or f"order-key-{next(_KEY_COUNTER):04d}"
    return client.post("/api/genie/chat", headers=request_headers, json=payload)


def _use_llm(client, llm: FakeLlmProvider) -> None:
    client.app.state.genie_llm = llm


def _add_dosa(client, headers, quantity: int = 1) -> None:
    response = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0001", "quantity": quantity},
    )
    assert response.status_code == 200, response.text


def _preview(client, headers, conversation_id: str | None = None):
    _use_llm(
        client,
        FakeLlmProvider(turns=[(ToolProposal(name="preview_order", arguments={}),)]),
    )
    return _chat(client, headers, "preview my cart", conversation_id=conversation_id)


def test_preview_keeps_confirmation_on_the_server(client, monkeypatch):
    headers = _register(client, "order-preview@example.com")
    _add_dosa(client, headers)
    seen: list[dict] = []
    original = GenieMcpClient.call_tool

    async def tracking(self, name, arguments=None):
        result = await original(self, name, arguments)
        if name == "preview_order":
            seen.append(dict(arguments or {}))
        return result

    monkeypatch.setattr(GenieMcpClient, "call_tool", tracking)
    response = _preview(client, headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "awaiting_confirmation"
    assert "Reply yes to place this order" in body["messages"][-1]["content"]
    assert "confirmation_id" not in response.text
    stored = client.app.state.genie_store.snapshot(body["conversation_id"])
    assert stored is not None
    assert stored.confirmation_id
    assert stored.confirmation_id not in body["messages"][-1]["content"]
    assert seen == [{"reconfirm": False}]
    llm = client.app.state.genie_llm
    assert llm.turn_requests
    assert all(
        "place_order" not in {tool.name for tool in request.tools} for request in llm.turn_requests
    )


def test_yes_without_preview_does_not_place(client):
    headers = _register(client, "order-yes-early@example.com")
    _add_dosa(client, headers)
    _use_llm(client, FakeLlmProvider(turns=["I still need to preview the cart."]))
    response = _chat(client, headers, "yes")
    assert response.status_code == 200
    assert client.get("/api/cart", headers=headers).json()["items"]
    assert response.json()["state"] != "ordered"


def test_model_cannot_place_or_supply_a_confirmation_id(client, monkeypatch):
    headers = _register(client, "order-model-place@example.com")
    _add_dosa(client, headers)
    executed: list[str] = []
    original = GenieMcpClient.call_tool

    async def tracking(self, name, arguments=None):
        executed.append(name)
        return await original(self, name, arguments)

    monkeypatch.setattr(GenieMcpClient, "call_tool", tracking)
    _use_llm(
        client,
        FakeLlmProvider(
            turns=[(ToolProposal(name="place_order", arguments={"confirmation_id": "abc"}),)]
        ),
    )
    response = _chat(client, headers, "place it now")
    assert response.status_code == 200
    assert response.json()["messages"][-1]["content"] == placement_refused()
    assert executed == []
    assert client.get("/api/cart", headers=headers).json()["items"]


def test_explicit_yes_places_once_and_retry_is_idempotent(client, monkeypatch):
    headers = _register(client, "order-place@example.com")
    _add_dosa(client, headers)
    preview = _preview(client, headers)
    conversation_id = preview.json()["conversation_id"]
    placed_calls = {"count": 0}
    original = GenieMcpClient.call_tool

    async def tracking(self, name, arguments=None):
        if name == "place_order":
            placed_calls["count"] += 1
            assert arguments is not None
            assert "confirmation_id" in arguments
        return await original(self, name, arguments)

    monkeypatch.setattr(GenieMcpClient, "call_tool", tracking)
    _use_llm(client, FakeLlmProvider(turns=["should not be used"]))
    placed = _chat(
        client,
        headers,
        "yes",
        idempotency_key="order-place-yes",
        conversation_id=conversation_id,
    )
    assert placed.status_code == 200, placed.text
    assert placed.json()["state"] == "ordered"
    assert "is placed" in placed.json()["messages"][-1]["content"]
    assert "confirmation_id" not in placed.text
    assert client.get("/api/cart", headers=headers).json()["items"] == []
    assert placed_calls["count"] == 1
    stored = client.app.state.genie_store.snapshot(conversation_id)
    assert stored is not None
    assert stored.last_order_id
    assert stored.confirmation_id is None

    retry = _chat(
        client,
        headers,
        "yes",
        idempotency_key="order-place-yes",
        conversation_id=conversation_id,
    )
    assert retry.status_code == 200
    assert retry.json() == placed.json()
    assert placed_calls["count"] == 1
    tracked = client.get(f"/api/orders/{stored.last_order_id}", headers=headers)
    assert tracked.status_code == 200
    assert tracked.json()["status"] == "PLACED"


def test_budget_requires_reconfirmation_before_placement(client):
    headers = _register(client, "order-budget@example.com", budget=300)
    _add_dosa(client, headers)
    preview = _preview(client, headers)
    assert preview.status_code == 200, preview.text
    conversation_id = preview.json()["conversation_id"]
    assert preview.json()["state"] == "awaiting_reconfirmation"
    assert "second confirmation" in preview.json()["messages"][-1]["content"]
    stored = client.app.state.genie_store.snapshot(conversation_id)
    assert stored is not None
    assert stored.confirmation_id is None

    _use_llm(client, FakeLlmProvider(turns=["unused"]))
    continued = _chat(client, headers, "yes", conversation_id=conversation_id)
    assert continued.status_code == 200, continued.text
    assert continued.json()["state"] == "awaiting_confirmation"
    assert "Reply yes to place this order" in continued.json()["messages"][-1]["content"]
    assert client.get("/api/cart", headers=headers).json()["items"]
    stored = client.app.state.genie_store.snapshot(conversation_id)
    assert stored is not None
    assert stored.confirmation_id

    placed = _chat(client, headers, "yes", conversation_id=conversation_id)
    assert placed.status_code == 200, placed.text
    assert placed.json()["state"] == "ordered"
    assert client.get("/api/cart", headers=headers).json()["items"] == []


def test_model_reconfirm_does_not_skip_the_user_yes(client, monkeypatch):
    headers = _register(client, "order-reconfirm-model@example.com", budget=300)
    _add_dosa(client, headers)
    seen: list[dict] = []
    original = GenieMcpClient.call_tool

    async def tracking(self, name, arguments=None):
        if name == "preview_order":
            seen.append(dict(arguments or {}))
        return await original(self, name, arguments)

    monkeypatch.setattr(GenieMcpClient, "call_tool", tracking)
    _use_llm(
        client,
        FakeLlmProvider(
            turns=[(ToolProposal(name="preview_order", arguments={"reconfirm": True}),)]
        ),
    )
    response = _chat(client, headers, "preview my cart")
    assert response.status_code == 200, response.text
    assert seen == [{"reconfirm": False}]
    assert response.json()["state"] == "awaiting_reconfirmation"
    stored = client.app.state.genie_store.snapshot(response.json()["conversation_id"])
    assert stored is not None
    assert stored.confirmation_id is None
    assert client.get("/api/cart", headers=headers).json()["items"]


def test_cart_change_invalidates_confirmation_before_yes(client):
    headers = _register(client, "order-cart-change@example.com")
    _add_dosa(client, headers)
    preview = _preview(client, headers)
    conversation_id = preview.json()["conversation_id"]
    changed = client.patch("/api/cart/items/D0001", headers=headers, json={"quantity": 2})
    assert changed.status_code == 200
    _use_llm(client, FakeLlmProvider(turns=["The cart changed. I can preview it again."]))
    response = _chat(client, headers, "yes", conversation_id=conversation_id)
    assert response.status_code == 200
    assert response.json()["state"] != "ordered"
    assert client.get("/api/cart", headers=headers).json()["items"][0]["quantity"] == 2


def test_cancel_requires_ownership(client):
    owner = _register(client, "order-owner@example.com")
    stranger = _register(client, "order-stranger@example.com")
    _add_dosa(client, owner)
    preview = client.post("/api/orders/preview", headers=owner, json={"reconfirm": False})
    placed = client.post(
        "/api/orders",
        headers=owner,
        json={"confirmation_id": preview.json()["confirmation_id"]},
    )
    assert placed.status_code == 200, placed.text
    order_id = placed.json()["id"]

    _use_llm(
        client,
        FakeLlmProvider(
            turns=[(ToolProposal(name="cancel_order", arguments={"order_id": order_id}),)]
        ),
    )
    denied = _chat(client, stranger, "cancel that order")
    assert denied.status_code == 200, denied.text
    assert "cancelled" not in denied.json()["messages"][-1]["content"].lower()
    still_there = client.get(f"/api/orders/{order_id}", headers=owner)
    assert still_there.status_code == 200
    assert still_there.json()["status"] != "CANCELLED"

    _use_llm(
        client,
        FakeLlmProvider(
            turns=[(ToolProposal(name="cancel_order", arguments={"order_id": order_id}),)]
        ),
    )
    cancelled = _chat(client, owner, "cancel my order")
    assert cancelled.status_code == 200, cancelled.text
    assert "cancelled" in cancelled.json()["messages"][-1]["content"].lower()
    tracked = client.get(f"/api/orders/{order_id}", headers=owner)
    assert tracked.json()["status"] == "CANCELLED"


def test_genie_enforces_diet_allergen_and_closed_restaurant_guardrails(client):
    veg = _register(
        client,
        "order-guard@example.com",
        diet="veg",
        allergens=["peanut"],
    )
    for dish_id in ("D0002", "D0010", "D0301"):
        _use_llm(
            client,
            FakeLlmProvider(
                turns=[
                    (ToolProposal(name="add_to_cart", arguments={"dish_id": dish_id}),),
                    "That dish cannot be added.",
                ]
            ),
        )
        response = _chat(client, veg, f"add {dish_id}")
        assert response.status_code == 200, response.text
        assert client.get("/api/cart", headers=veg).json()["items"] == []

    jain = _register(client, "order-jain@example.com", diet="jain")
    _use_llm(
        client,
        FakeLlmProvider(
            turns=[
                (ToolProposal(name="add_to_cart", arguments={"dish_id": "D0001"}),),
                "That dish cannot be added.",
            ]
        ),
    )
    denied = _chat(client, jain, "add a dosa")
    assert denied.status_code == 200
    assert client.get("/api/cart", headers=jain).json()["items"] == []
