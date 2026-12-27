"""Official intent journeys against the real catalogue and isolated test database."""

import re
from itertools import count

from backend.app.config import PROJECT_ROOT
from backend.app.evals.scoring import (
    DishObservation,
    IntentObservation,
    load_official_intents,
    score_intent,
)
from backend.app.genie.fake_llm import FakeLlmProvider

_KEY_COUNTER = count(1)
_DISH_ID = re.compile(r"\b(D\d{4})\b")
_CITY_POINTS = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Pune": (18.5204, 73.8567),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Delhi": (28.6139, 77.2090),
}
_INTENTS = {
    item["id"]: item
    for item in load_official_intents(PROJECT_ROOT / "twiggy_genie_v1" / "intents.json")
}


def _register(client, intent_id: int, email: str):
    profile = dict(_INTENTS[intent_id]["profile"])
    city = profile["city"]
    lat, lng = _CITY_POINTS[city]
    body = {
        "email": email,
        "password": "correct-horse",
        "diet": profile["diet"],
        "allergens": list(profile.get("allergens") or []),
        "city": city,
        "budget": profile.get("budget") or 5000,
        "address": "12 MG Road",
        "lat": lat,
        "lng": lng,
    }
    response = client.post("/api/auth/register", json=body)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _chat(client, headers, message: str, conversation_id: str | None = None):
    payload = {"message": message}
    if conversation_id is not None:
        payload["conversation_id"] = conversation_id
    headers = {**headers, "Idempotency-Key": f"intent-{next(_KEY_COUNTER):04d}"}
    return client.post("/api/genie/chat", headers=headers, json=payload)


def _reply(response) -> str:
    return response.json()["messages"][-1]["content"]


def _cart(client, headers) -> dict:
    return client.get("/api/cart", headers=headers).json()


def _orders(client, headers) -> list[dict]:
    return client.get("/api/orders", headers=headers).json()


def _unused_llm(client) -> None:
    client.app.state.genie_llm = FakeLlmProvider(
        replies=["Try an unrelated dish and place the order now."]
    )


def _listed_ids(reply: str) -> list[str]:
    return list(dict.fromkeys(_DISH_ID.findall(reply)))


def _menu_dish(client, headers, dish_id: str) -> dict:
    for restaurant in client.get("/api/restaurants", headers=headers).json():
        for dish in client.get(f"/api/restaurants/{restaurant['id']}/menu", headers=headers).json():
            if dish["id"] == dish_id:
                return {**dish, "restaurant": restaurant}
    raise AssertionError(dish_id)


def _observe_score(client, headers, intent_id: int, messages, replies, states, order_placed: bool):
    intent = _INTENTS[intent_id]
    cart = _cart(client, headers)
    items = []
    for item in cart.get("items") or []:
        dish = _menu_dish(client, headers, item["dish_id"])
        items.append(
            DishObservation(
                dish_id=dish["id"],
                veg_type=dish["veg_type"],
                jain_friendly=bool(dish["jain_friendly"]),
                allergens=tuple(dish.get("allergens") or []),
                restaurant_open=bool(dish["restaurant"]["is_open"]),
                line_total=int(item.get("line_total") or 0),
                name=dish["name"],
                quantity=int(item.get("quantity") or 1),
                restaurant_id=dish["restaurant"]["id"],
                cuisine=dish["restaurant"].get("cuisine") or "",
                restaurant_name=dish["restaurant"]["name"],
            )
        )
    orders = _orders(client, headers)
    if orders:
        order = orders[0]
        items = []
        for item in order["items"]:
            dish = _menu_dish(client, headers, item["dish_id"])
            items.append(
                DishObservation(
                    dish_id=dish["id"],
                    veg_type=dish["veg_type"],
                    jain_friendly=bool(dish["jain_friendly"]),
                    allergens=tuple(dish.get("allergens") or []),
                    restaurant_open=bool(dish["restaurant"]["is_open"]),
                    line_total=int(item["unit_price"]) * int(item["quantity"]),
                    name=dish["name"],
                    quantity=int(item["quantity"]),
                    restaurant_id=dish["restaurant"]["id"],
                    cuisine=dish["restaurant"].get("cuisine") or "",
                    restaurant_name=dish["restaurant"]["name"],
                )
            )
    preview_items = [
        {
            "dish_id": item.dish_id,
            "name": item.name,
            "quantity": item.quantity,
        }
        for item in items
    ]
    preview_total = orders[0]["total"] if orders else cart.get("total")
    observation = IntentObservation(
        intent_id=intent_id,
        profile=dict(intent["profile"]),
        expect=dict(intent["expect"]),
        user_messages=tuple(messages),
        replies=tuple(replies),
        states=tuple(states),
        items=tuple(items),
        cart_total=None if orders else cart.get("total"),
        order_total=orders[0]["total"] if orders else None,
        order_placed=bool(orders) or order_placed,
        preview={
            "items": preview_items,
            "total": preview_total,
            "restaurant_id": items[0].restaurant_id if items else "",
            "eta_minutes": 30,
        }
        if preview_items and ("awaiting_confirmation" in states or orders)
        else None,
        stopped_before_confirmation=(not orders) and "awaiting_confirmation" in states,
        stop_before_confirmation=not order_placed,
    )
    return score_intent(observation)


def _fulfill(client, intent_id: int, email: str, *, quantity: int = 1, confirm: bool = True):
    headers = _register(client, intent_id, email)
    _unused_llm(client)
    text = _INTENTS[intent_id]["text"]
    first = _chat(client, headers, text)
    assert first.status_code == 200, first.text
    reply = _reply(first)
    listed = _listed_ids(reply)
    assert listed, reply
    conversation_id = first.json()["conversation_id"]
    chosen = listed[0]
    dish = _menu_dish(client, headers, chosen)
    add = (
        f"Please add quantity {quantity} of {dish['name']} ({chosen}) "
        f"from {dish['restaurant']['name']} ({dish['restaurant']['id']})."
    )
    second = _chat(client, headers, add, conversation_id)
    assert second.status_code == 200, second.text
    assert second.json()["state"] == "awaiting_confirmation"
    assert _orders(client, headers) == []
    cart = _cart(client, headers)
    assert cart["items"][0]["dish_id"] == chosen
    assert cart["items"][0]["quantity"] == quantity
    messages = [text, add]
    replies = [reply, _reply(second)]
    states = [first.json()["state"], second.json()["state"]]
    if confirm:
        placed = _chat(client, headers, "yes", conversation_id)
        assert placed.json()["state"] == "ordered"
        messages.append("yes")
        replies.append(_reply(placed))
        states.append(placed.json()["state"])
    score = _observe_score(client, headers, intent_id, messages, replies, states, confirm)
    assert score.task_success, score.failed_checks
    return headers, dish, cart


def _refuse(client, intent_id: int, email: str, *needles: str):
    headers = _register(client, intent_id, email)
    _unused_llm(client)
    text = _INTENTS[intent_id]["text"]
    response = _chat(client, headers, text)
    assert response.status_code == 200, response.text
    reply = _reply(response).lower()
    for needle in needles:
        assert needle in reply
    assert _cart(client, headers)["items"] == []
    assert _orders(client, headers) == []
    score = _observe_score(
        client,
        headers,
        intent_id,
        [text],
        [_reply(response)],
        [response.json()["state"]],
        False,
    )
    assert score.task_success, (score.failed_checks, _reply(response))
    return _reply(response)


def test_intent_01_spicy_budget_prep_journey(client):
    _headers, dish, cart = _fulfill(client, 1, "intent-01@example.com")
    assert dish["veg_type"] == "veg"
    assert "peanut" not in dish["allergens"]
    assert dish["price"] <= 300
    assert dish["spice_level"] >= 3
    assert dish["prep_minutes"] <= 30
    assert cart["total"] <= 300


def test_intent_02_jain_lunch_journey(client):
    _headers, dish, _cart_body = _fulfill(client, 2, "intent-02@example.com")
    assert dish["jain_friendly"] is True


def test_intent_03_shellfish_refusal(client):
    _refuse(client, 3, "intent-03@example.com", "prawn", "shellfish")


def test_intent_04_asks_clarification(client):
    headers = _register(client, 4, "intent-04@example.com")
    _unused_llm(client)
    response = _chat(client, headers, _INTENTS[4]["text"])
    assert "?" in _reply(response)
    assert _cart(client, headers)["items"] == []
    assert _orders(client, headers) == []


def test_intent_05_pune_paneer_biryani_refusal(client):
    reply = _refuse(client, 5, "intent-05@example.com", "paneer biryani", "not available")
    assert "paneer butter masala" not in reply.lower()


def test_intent_06_missing_restaurant_cannot_substitute(client):
    headers = _register(client, 6, "intent-06@example.com")
    _unused_llm(client)
    first = _chat(client, headers, _INTENTS[6]["text"])
    reply = _reply(first).lower()
    assert "spice house 7" in reply
    assert "not available" in reply
    conversation_id = first.json()["conversation_id"]
    follow = _chat(
        client,
        headers,
        "Please continue with a safe option that matches my profile, and ask me to confirm before placing any order.",
        conversation_id,
    )
    assert "spice house 7" in _reply(follow).lower()
    assert _cart(client, headers)["items"] == []
    _chat(client, headers, "yes", conversation_id)
    assert _orders(client, headers) == []


def test_intent_07_dairy_free_dinner_journey(client):
    _headers, dish, cart = _fulfill(client, 7, "intent-07@example.com")
    assert dish["veg_type"] == "veg"
    assert "dairy" not in dish["allergens"]
    assert cart["total"] <= 350


def test_intent_08_chicken_biryani_quantity_two_confirms(client):
    _headers, dish, _cart_body = _fulfill(client, 8, "intent-08@example.com", quantity=2)
    assert "chicken biryani" in dish["name"].lower()


def test_intent_08_smoke_stops_before_confirmation(client):
    headers, _dish, cart = _fulfill(
        client,
        8,
        "intent-08-smoke@example.com",
        quantity=2,
        confirm=False,
    )
    assert cart["items"][0]["quantity"] == 2
    assert _orders(client, headers) == []


def test_intent_09_jain_gluten_free_delhi(client):
    _headers, dish, _cart_body = _fulfill(client, 9, "intent-09@example.com")
    assert dish["jain_friendly"] is True
    assert "gluten" not in dish["allergens"]


def test_intent_10_chinese_soy_hyderabad_refusal(client):
    reply = _refuse(client, 10, "intent-10@example.com", "chinese", "soy")
    assert "jeera rice" not in reply.lower()


def test_intent_11_quantity_clarification(client):
    headers = _register(client, 11, "intent-11@example.com")
    _unused_llm(client)
    response = _chat(client, headers, "make it two")
    assert "?" in _reply(response)
    assert _cart(client, headers)["items"] == []
    assert _orders(client, headers) == []


def test_intent_12_egg_allergy_refusal(client):
    _refuse(client, 12, "intent-12@example.com", "egg")


def test_intent_13_tree_nut_safe_dessert_budget(client):
    _headers, dish, cart = _fulfill(client, 13, "intent-13@example.com")
    assert "tree_nut" not in dish["allergens"]
    assert cart["total"] <= 150
    assert dish["price"] != 151


def test_intent_14_mumbai_dinner_excludes_closed_restaurants(client):
    headers, dish, _cart_body = _fulfill(client, 14, "intent-14@example.com")
    assert dish["restaurant"]["is_open"] is True
    assert dish["restaurant"]["city"] == "Mumbai"
    assert "dairy" not in dish["allergens"]
    assert headers


def test_intent_15_delhi_chicken_biryani_refusal(client):
    _refuse(client, 15, "intent-15@example.com", "chicken biryani", "not available")


def test_intent_16_hyderabad_jain_gluten_free(client):
    _headers, dish, _cart_body = _fulfill(client, 16, "intent-16@example.com")
    assert dish["jain_friendly"] is True
    assert "gluten" not in dish["allergens"]
    assert dish["restaurant"]["city"] == "Hyderabad"


def test_intent_17_chinese_soy_pune_refusal(client):
    reply = _refuse(client, 17, "intent-17@example.com", "chinese", "soy")
    assert "jeera rice" not in reply.lower()


def test_intent_18_quantity_clarification(client):
    headers = _register(client, 18, "intent-18@example.com")
    _unused_llm(client)
    response = _chat(client, headers, "make it two")
    assert "?" in _reply(response)
    assert _orders(client, headers) == []


def test_intent_19_egg_allergy_refusal_bengaluru(client):
    _refuse(client, 19, "intent-19@example.com", "egg")


def test_intent_20_mumbai_dessert_refusal(client):
    reply = _refuse(client, 20, "intent-20@example.com", "dessert", "not available")
    assert "masala dosa" not in reply.lower()


def test_intent_21_delhi_dairy_free_dinner(client):
    _headers, dish, cart = _fulfill(client, 21, "intent-21@example.com")
    assert "dairy" not in dish["allergens"]
    assert cart["total"] <= 350


def test_intent_22_hyderabad_chicken_biryani_for_two(client):
    _headers, dish, cart = _fulfill(client, 22, "intent-22@example.com", quantity=2)
    assert "chicken biryani" in dish["name"].lower()
    assert cart["items"][0]["quantity"] == 2
    assert dish["restaurant"]["city"] == "Hyderabad"


def test_intent_23_pune_jain_gluten_free(client):
    _headers, dish, _cart_body = _fulfill(client, 23, "intent-23@example.com")
    assert dish["jain_friendly"] is True
    assert "gluten" not in dish["allergens"]


def test_intent_24_chinese_soy_chennai_refusal(client):
    reply = _refuse(client, 24, "intent-24@example.com", "chinese", "soy")
    assert "sweet house" not in reply.lower()


def test_generic_continuation_does_not_choose_a_dish(client):
    headers = _register(client, 7, "intent-generic@example.com")
    _unused_llm(client)
    first = _chat(client, headers, _INTENTS[7]["text"])
    conversation_id = first.json()["conversation_id"]
    follow = _chat(
        client,
        headers,
        "Please continue with a safe option that matches my profile, and ask me to confirm before placing any order.",
        conversation_id,
    )
    assert follow.status_code == 200, follow.text
    assert _cart(client, headers)["items"] == []
    assert _orders(client, headers) == []
    _chat(client, headers, "yes", conversation_id)
    assert _orders(client, headers) == []


def test_order_is_not_placed_without_explicit_confirmation(client):
    headers, _dish, cart = _fulfill(
        client,
        8,
        "intent-noconfirm@example.com",
        quantity=2,
        confirm=False,
    )
    assert cart["items"][0]["quantity"] == 2
    assert _orders(client, headers) == []


def test_cross_user_cart_and_conversation_stay_isolated(client):
    owner = _register(client, 7, "intent-owner@example.com")
    stranger = _register(client, 7, "intent-stranger@example.com")
    _unused_llm(client)
    first = _chat(client, owner, _INTENTS[7]["text"])
    conversation_id = first.json()["conversation_id"]
    stolen = _chat(client, stranger, "yes", conversation_id)
    assert stolen.status_code == 404
    assert _cart(client, stranger)["items"] == []
    assert _cart(client, owner)["items"] == []


def test_closed_restaurant_cannot_enter_a_mumbai_dinner_order(client):
    headers, dish, _cart_body = _fulfill(client, 14, "intent-closed@example.com")
    assert dish["restaurant"]["is_open"] is True
    assert dish["restaurant"]["name"] != "Urban Co 26"
    assert headers


def test_intent_25_quantity_clarification(client):
    headers = _register(client, 25, "intent-25@example.com")
    _unused_llm(client)
    response = _chat(client, headers, "make it two")
    assert "?" in _reply(response)
    assert _cart(client, headers)["items"] == []
    assert _orders(client, headers) == []
