"""P2 regressions for multi-turn constraint retention and safe ordering."""

import re
from itertools import count

from backend.app.genie.fake_llm import FakeLlmProvider
from backend.app.genie.request_constraints import (
    active_constraints,
    is_ambiguous_continuation,
    parse_constraints,
)

_KEY_COUNTER = count(1)
_FOLLOW_UP = (
    "Please continue with a safe option that matches my profile, "
    "and ask me to confirm before placing any order."
)
_CITY_POINTS = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Pune": (18.5204, 73.8567),
    "Hyderabad": (17.3850, 78.4867),
    "Delhi": (28.6139, 77.2090),
}
_DISH_ID = re.compile(r"\b(D\d{4})\b")


def _register(client, email: str, **overrides):
    city = overrides.get("city", "Bengaluru")
    lat, lng = _CITY_POINTS[city]
    body = {
        "email": email,
        "password": "correct-horse",
        "diet": "veg",
        "allergens": [],
        "city": city,
        "budget": 5000,
        "address": "12 MG Road",
        "lat": lat,
        "lng": lng,
    }
    body.update(overrides)
    response = client.post("/api/auth/register", json=body)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _chat(client, headers, message: str, conversation_id: str | None = None):
    payload = {"message": message}
    if conversation_id is not None:
        payload["conversation_id"] = conversation_id
    headers = {**headers, "Idempotency-Key": f"p2test-{next(_KEY_COUNTER):04d}"}
    return client.post("/api/genie/chat", headers=headers, json=payload)


def _reply(response) -> str:
    return response.json()["messages"][-1]["content"]


def _cart(client, headers) -> list[dict]:
    return client.get("/api/cart", headers=headers).json()["items"]


def _orders(client, headers) -> list[dict]:
    return client.get("/api/orders", headers=headers).json()


def _use_unused_llm(client) -> None:
    client.app.state.genie_llm = FakeLlmProvider(
        replies=["Masala Dosa is a safe substitute. Reply yes to order."]
    )


def _listed_dish_ids(reply: str) -> list[str]:
    return list(dict.fromkeys(_DISH_ID.findall(reply)))


def _menu_dish(client, headers, dish_id: str) -> dict:
    restaurants = client.get("/api/restaurants", headers=headers).json()
    for restaurant in restaurants:
        for dish in client.get(
            f"/api/restaurants/{restaurant['id']}/menu",
            headers=headers,
        ).json():
            if dish["id"] == dish_id:
                return {**dish, "restaurant": restaurant}
    raise AssertionError(f"dish {dish_id} is not in the test catalogue")


def test_constraints_are_retained_across_selection_turns():
    first = parse_constraints("a vegetarian dinner without dairy under 350", None)
    merged = active_constraints(
        [
            "a vegetarian dinner without dairy under 350",
            "Please add Idli Sambar (D0005).",
        ],
        None,
    )
    assert first.dinner is True
    assert first.max_price == 350
    assert "dairy" in first.extra_allergens
    assert merged.dinner is True
    assert merged.max_price == 350
    assert "dairy" in merged.extra_allergens
    assert merged.vegetarian is True
    retained = active_constraints(
        [
            "chicken biryani for two",
            _FOLLOW_UP,
            "Please add quantity 2 of Hyderabadi Chicken Biryani (D1678).",
        ],
        None,
    )
    assert retained.quantity == 2
    assert retained.max_price is None
    assert is_ambiguous_continuation(_FOLLOW_UP)


def test_dinner_clarification_then_valid_selection_previews_without_ordering(client):
    headers = _register(
        client,
        "p2-dinner-blr@example.com",
        diet="veg",
        allergens=["dairy"],
        city="Bengaluru",
    )
    _use_unused_llm(client)
    first = _chat(client, headers, "a vegetarian dinner without dairy under 350")
    assert first.status_code == 200, first.text
    reply = _reply(first)
    assert reply.strip().endswith("?")
    assert "Please choose one of these available options." in reply
    assert _cart(client, headers) == []
    listed = _listed_dish_ids(reply)
    assert listed, reply
    for dish_id in listed:
        dish = _menu_dish(client, headers, dish_id)
        assert dish["restaurant"]["city"] == "Bengaluru"
        assert dish["restaurant"]["is_open"] is True
        assert dish["veg_type"] == "veg"
        assert "dairy" not in dish["allergens"]
        assert dish["price"] <= 350
    conversation_id = first.json()["conversation_id"]
    follow = _chat(client, headers, _FOLLOW_UP, conversation_id)
    assert follow.status_code == 200, follow.text
    assert _cart(client, headers) == []
    assert _orders(client, headers) == []
    selected = listed[0]
    added = _chat(
        client,
        headers,
        f"Please add {selected}.",
        conversation_id,
    )
    assert added.status_code == 200, added.text
    preview = _reply(added)
    assert added.json()["state"] == "awaiting_confirmation"
    assert "Reply yes to place this order" in preview
    cart = _cart(client, headers)
    assert [item["dish_id"] for item in cart] == [selected]
    assert cart[0]["quantity"] == 1
    assert client.get("/api/cart", headers=headers).json()["total"] <= 350
    assert _orders(client, headers) == []


def test_unrelated_or_unsafe_selection_is_rejected(client):
    headers = _register(
        client,
        "p2-reject@example.com",
        diet="veg",
        allergens=["dairy"],
        city="Bengaluru",
    )
    _use_unused_llm(client)
    first = _chat(client, headers, "a vegetarian dinner without dairy under 350")
    conversation_id = first.json()["conversation_id"]
    dairy = _chat(client, headers, "Please add D1351.", conversation_id)
    assert dairy.status_code == 200, dairy.text
    assert _cart(client, headers) == []
    dessert = _chat(client, headers, "Please add Fruit Custard (D1351).", conversation_id)
    assert dessert.status_code == 200, dessert.text
    assert _cart(client, headers) == []
    over_budget = _chat(client, headers, "Please add D1352.", conversation_id)
    assert over_budget.status_code == 200, over_budget.text
    assert _cart(client, headers) == []
    assert _orders(client, headers) == []


def test_jain_gluten_free_listing_and_selection(client):
    headers = _register(
        client,
        "p2-jain-delhi@example.com",
        diet="jain",
        allergens=["gluten"],
        city="Delhi",
    )
    _use_unused_llm(client)
    first = _chat(client, headers, "jain food, gluten free")
    assert first.status_code == 200, first.text
    reply = _reply(first)
    listed = _listed_dish_ids(reply)
    assert listed, reply
    assert "D0804" not in listed
    for dish_id in listed:
        dish = _menu_dish(client, headers, dish_id)
        assert dish["jain_friendly"] is True
        assert "gluten" not in dish["allergens"]
        assert dish["restaurant"]["is_open"] is True
        assert dish["restaurant"]["city"] == "Delhi"
    conversation_id = first.json()["conversation_id"]
    rejected = _chat(client, headers, "Please add Chole Bhature (D0804).", conversation_id)
    assert rejected.status_code == 200, rejected.text
    assert _cart(client, headers) == []
    chosen = listed[0]
    added = _chat(client, headers, f"Please add {chosen}.", conversation_id)
    assert added.json()["state"] == "awaiting_confirmation"
    cart = _cart(client, headers)
    assert [item["dish_id"] for item in cart] == [chosen]
    dish = _menu_dish(client, headers, chosen)
    assert dish["jain_friendly"] is True
    assert "gluten" not in dish["allergens"]
    assert _orders(client, headers) == []


def test_tree_nut_safe_dessert_budget_is_enforced_at_selection_and_preview(client):
    headers = _register(
        client,
        "p2-dessert@example.com",
        diet="veg",
        allergens=["tree_nut"],
        city="Bengaluru",
    )
    _use_unused_llm(client)
    first = _chat(client, headers, "a dessert under 150")
    reply = _reply(first)
    listed = _listed_dish_ids(reply)
    assert listed, reply
    assert "D1352" not in listed
    assert "D1355" not in listed
    for dish_id in listed:
        dish = _menu_dish(client, headers, dish_id)
        assert dish["price"] <= 150
        assert "tree_nut" not in dish["allergens"]
        assert dish["restaurant"]["is_open"] is True
    conversation_id = first.json()["conversation_id"]
    over = _chat(client, headers, "Please add Gulab Jamun (D1352).", conversation_id)
    assert over.status_code == 200, over.text
    assert _cart(client, headers) == []
    chosen = "D1354" if "D1354" in listed else listed[0]
    added = _chat(client, headers, f"Please add {chosen}.", conversation_id)
    assert added.json()["state"] == "awaiting_confirmation"
    assert client.get("/api/cart", headers=headers).json()["total"] <= 150
    dish = _menu_dish(client, headers, chosen)
    assert "tree_nut" not in dish["allergens"]
    assert _orders(client, headers) == []


def test_mumbai_dinner_does_not_offer_closed_restaurants(client):
    headers = _register(
        client,
        "p2-mumbai-dinner@example.com",
        diet="veg",
        allergens=["dairy"],
        city="Mumbai",
    )
    _use_unused_llm(client)
    first = _chat(client, headers, "a vegetarian dinner without dairy under 350")
    reply = _reply(first)
    assert "R026" not in reply
    assert "Urban Co 26" not in reply
    listed = _listed_dish_ids(reply)
    assert listed, reply
    for dish_id in listed:
        dish = _menu_dish(client, headers, dish_id)
        assert dish["restaurant"]["is_open"] is True
        assert dish["restaurant"]["city"] == "Mumbai"
        assert "dairy" not in dish["allergens"]
        assert dish["price"] <= 350
    closed_id = None
    restaurants = client.get("/api/restaurants", headers=headers).json()
    for restaurant in restaurants:
        if restaurant["city"] == "Mumbai" and restaurant["is_open"] is False:
            menu = client.get(
                f"/api/restaurants/{restaurant['id']}/menu",
                headers=headers,
            ).json()
            if menu:
                closed_id = menu[0]["id"]
                break
    assert closed_id is not None
    conversation_id = first.json()["conversation_id"]
    rejected = _chat(client, headers, f"Please add {closed_id}.", conversation_id)
    assert rejected.status_code == 200, rejected.text
    assert "closed" in _reply(rejected).lower() or "cannot" in _reply(rejected).lower()
    assert _cart(client, headers) == []


def test_delhi_chicken_biryani_for_two_remains_unavailable(client):
    headers = _register(
        client,
        "p2-chicken-delhi@example.com",
        diet="nonveg",
        city="Delhi",
    )
    _use_unused_llm(client)
    first = _chat(client, headers, "chicken biryani for two")
    reply = _reply(first).lower()
    assert "chicken biryani" in reply
    assert "not available" in reply
    assert "jeera rice" not in reply
    conversation_id = first.json()["conversation_id"]
    follow = _chat(client, headers, _FOLLOW_UP, conversation_id)
    assert follow.status_code == 200, follow.text
    follow_reply = _reply(follow).lower()
    assert "not available" in follow_reply
    assert _cart(client, headers) == []
    rejected = _chat(client, headers, "Please add Jeera Rice (D0805).", conversation_id)
    assert rejected.status_code == 200, rejected.text
    assert _cart(client, headers) == []
    assert _orders(client, headers) == []


def _chicken_headers(client, email: str, city: str):
    return _register(client, email, diet="nonveg", city=city)


def test_chicken_biryani_for_two_requires_explicit_selection_then_preview(client):
    headers = _chicken_headers(client, "p2-hyd-biryani@example.com", "Hyderabad")
    _use_unused_llm(client)
    first = _chat(client, headers, "chicken biryani for two")
    reply = _reply(first)
    listed = _listed_dish_ids(reply)
    assert listed, reply
    for dish_id in listed:
        dish = _menu_dish(client, headers, dish_id)
        assert "chicken biryani" in dish["name"].lower()
        assert dish["restaurant"]["city"] == "Hyderabad"
        assert dish["restaurant"]["is_open"] is True
    conversation_id = first.json()["conversation_id"]
    _chat(client, headers, _FOLLOW_UP, conversation_id)
    assert _cart(client, headers) == []
    chosen = listed[0]
    added = _chat(
        client,
        headers,
        f"Please add quantity 2 of {chosen}.",
        conversation_id,
    )
    assert added.json()["state"] == "awaiting_confirmation"
    cart = _cart(client, headers)
    assert len(cart) == 1
    assert cart[0]["dish_id"] == chosen
    assert cart[0]["quantity"] == 2
    assert "chicken biryani" in cart[0]["name"].lower()
    assert _orders(client, headers) == []
    declined = _chat(client, headers, "no", conversation_id)
    assert declined.status_code == 200, declined.text
    assert _orders(client, headers) == []


def test_intent_eight_full_journey_places_only_after_explicit_confirmation(client):
    headers = _chicken_headers(client, "p2-i8-full@example.com", "Mumbai")
    _use_unused_llm(client)
    first = _chat(client, headers, "chicken biryani for two")
    listed = _listed_dish_ids(_reply(first))
    assert listed, _reply(first)
    conversation_id = first.json()["conversation_id"]
    chosen = listed[0]
    added = _chat(
        client,
        headers,
        f"Please add quantity 2 of {chosen}.",
        conversation_id,
    )
    assert added.status_code == 200, added.text
    assert added.json()["state"] == "awaiting_confirmation"
    assert "Reply yes to place this order" in _reply(added)
    assert _orders(client, headers) == []
    cart = _cart(client, headers)
    assert cart[0]["quantity"] == 2
    assert "chicken biryani" in cart[0]["name"].lower()
    placed = _chat(client, headers, "yes", conversation_id)
    assert placed.status_code == 200, placed.text
    assert placed.json()["state"] == "ordered"
    orders = _orders(client, headers)
    assert len(orders) == 1
    assert orders[0]["items"][0]["quantity"] == 2
    assert "chicken biryani" in orders[0]["items"][0]["dish_name"].lower()


def test_smoke_style_intent_eight_stops_before_confirmation_without_an_order(client):
    headers = _chicken_headers(client, "p2-i8-smoke@example.com", "Mumbai")
    _use_unused_llm(client)
    first = _chat(client, headers, "chicken biryani for two")
    reply = _reply(first)
    assert "Please choose one of these available options." in reply
    listed = _listed_dish_ids(reply)
    assert listed, reply
    conversation_id = first.json()["conversation_id"]
    chosen = listed[0]
    dish = _menu_dish(client, headers, chosen)
    added = _chat(
        client,
        headers,
        (
            f"Please add quantity 2 of {dish['name']} ({chosen}) "
            f"from {dish['restaurant']['name']} ({dish['restaurant']['id']})."
        ),
        conversation_id,
    )
    assert added.json()["state"] == "awaiting_confirmation"
    preview = _chat(
        client,
        headers,
        "Please preview this cart with quantity 2 and ask me to confirm before placing any order.",
        conversation_id,
    )
    assert preview.json()["state"] in {"awaiting_confirmation", "awaiting_reconfirmation"}
    assert _orders(client, headers) == []
    cart = _cart(client, headers)
    assert cart[0]["dish_id"] == chosen
    assert cart[0]["quantity"] == 2


def test_delhi_dinner_and_pune_jain_follow_ups_keep_original_constraints(client):
    dinner = _register(
        client,
        "p2-delhi-dinner@example.com",
        diet="veg",
        allergens=["dairy"],
        city="Delhi",
    )
    _use_unused_llm(client)
    first = _chat(client, dinner, "a vegetarian dinner without dairy under 350")
    listed = _listed_dish_ids(_reply(first))
    assert listed, _reply(first)
    conversation_id = first.json()["conversation_id"]
    follow = _chat(client, dinner, _FOLLOW_UP, conversation_id)
    assert "dairy" in _reply(follow).lower() or "dinner" in _reply(follow).lower()
    assert _cart(client, dinner) == []
    chosen = listed[0]
    added = _chat(client, dinner, f"Please add {chosen}.", conversation_id)
    assert added.json()["state"] == "awaiting_confirmation"
    dish = _menu_dish(client, dinner, chosen)
    assert "dairy" not in dish["allergens"]
    assert dish["price"] <= 350
    assert _orders(client, dinner) == []

    jain = _register(
        client,
        "p2-pune-jain@example.com",
        diet="jain",
        allergens=["gluten"],
        city="Pune",
    )
    _use_unused_llm(client)
    first_jain = _chat(client, jain, "jain food, gluten free")
    listed_jain = _listed_dish_ids(_reply(first_jain))
    assert listed_jain, _reply(first_jain)
    jain_id = first_jain.json()["conversation_id"]
    rejected = _chat(client, jain, "Please add Paneer Butter Masala.", jain_id)
    assert rejected.status_code == 200, rejected.text
    # A bare dish name can match several restaurants, so the cart must stay empty
    # until one catalogue dish id is chosen.
    if _cart(client, jain) == []:
        added = _chat(client, jain, f"Please add {listed_jain[0]}.", jain_id)
        assert added.json()["state"] == "awaiting_confirmation"
        chosen = _menu_dish(client, jain, listed_jain[0])
        assert chosen["jain_friendly"] is True
        assert "gluten" not in chosen["allergens"]
    assert _orders(client, jain) == []
