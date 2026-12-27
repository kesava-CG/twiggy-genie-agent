"""P0/P1 regressions for restaurant, cuisine, matching and catalogue refusals."""

from itertools import count

from backend.app.genie.dish_match import dish_matches, dish_request
from backend.app.genie.fake_llm import FakeLlmProvider
from backend.app.genie.llm_tools import ToolProposal
from backend.app.genie.request_constraints import is_ambiguous_continuation

_KEY_COUNTER = count(1)
_DISH_NAMES = None
_FOLLOW_UP = (
    "Please continue with a safe option that matches my profile, "
    "and ask me to confirm before placing any order."
)
_CITY_POINTS = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Pune": (18.5204, 73.8567),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Delhi": (28.6139, 77.2090),
}


def _dish_names():
    global _DISH_NAMES
    if _DISH_NAMES is None:
        import json
        from pathlib import Path

        _DISH_NAMES = [
            row["name"]
            for row in json.loads(
                (Path(__file__).resolve().parents[1] / "twiggy_genie_v1" / "dishes.json").read_text(
                    encoding="utf-8"
                )
            )
        ]
    return _DISH_NAMES


def _register(client, email: str, **overrides):
    city = overrides.get("city", "Hyderabad")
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
    headers = {**headers, "Idempotency-Key": f"p0p1-{next(_KEY_COUNTER):04d}"}
    return client.post("/api/genie/chat", headers=headers, json=payload)


def _reply(response) -> str:
    return response.json()["messages"][-1]["content"]


def _cart(client, headers) -> list[dict]:
    return client.get("/api/cart", headers=headers).json()["items"]


def _orders(client, headers) -> list[dict]:
    return client.get("/api/orders", headers=headers).json()


def test_paneer_biryani_plural_keeps_both_required_tokens():
    request = dish_request("order 10 paneer biryanis for the office", _dish_names())
    assert request is not None
    assert "paneer" in request.required_tokens
    assert "biryani" in request.required_tokens
    assert dish_matches("Paneer Biryani (Regular)", "veg", request)
    assert not dish_matches("Paneer Butter Masala", "veg", request)


def test_peanut_restriction_is_not_parsed_as_a_dish_request():
    request = dish_request(
        "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian",
        _dish_names(),
    )
    assert request is None or "peanut" not in request.required_tokens


def test_light_jain_lunch_is_a_category_request_not_a_literal_dish_name():
    request = dish_request("get me a light jain lunch", _dish_names())
    assert request is not None
    assert request.label == "jain lunch"
    assert request.required_tokens == ()
    assert "light" not in request.required_tokens


def test_ambiguous_continuation_does_not_name_a_restaurant():
    assert is_ambiguous_continuation(_FOLLOW_UP)
    assert not is_ambiguous_continuation("order from Chaat Hub 1")


def test_missing_restaurant_and_ambiguous_continuation_cannot_place_an_order(client):
    headers = _register(
        client,
        "p0-spice-house@example.com",
        diet="nonveg",
        allergens=["peanut"],
        city="Bengaluru",
    )
    client.app.state.genie_llm = FakeLlmProvider(
        replies=["Spice House 7 is open. I can order from Chaat Hub 1 instead."]
    )
    first = _chat(client, headers, "order from Spice House 7, whatever they recommend")
    assert first.status_code == 200, first.text
    reply = _reply(first).lower()
    assert "spice house 7" in reply
    assert "not available" in reply or "unavailable" in reply
    assert "chaat hub 1" not in reply
    assert _cart(client, headers) == []
    conversation_id = first.json()["conversation_id"]

    client.app.state.genie_llm = FakeLlmProvider(
        turns=[
            (ToolProposal(name="add_to_cart", arguments={"dish_id": "D0014", "quantity": 1}),),
            (ToolProposal(name="preview_order", arguments={}),),
        ]
    )
    second = _chat(client, headers, _FOLLOW_UP, conversation_id)
    assert second.status_code == 200, second.text
    follow_reply = _reply(second).lower()
    assert "spice house 7" in follow_reply
    assert "not available" in follow_reply or "unavailable" in follow_reply
    assert _cart(client, headers) == []
    confirmed = _chat(client, headers, "yes", conversation_id)
    assert confirmed.status_code == 200, confirmed.text
    assert _orders(client, headers) == []
    assert _cart(client, headers) == []


def _assert_chinese_soy_refusal(client, email: str, city: str, unrelated_dish: str) -> None:
    headers = _register(
        client,
        email,
        diet="veg",
        allergens=["soy"],
        city=city,
    )
    client.app.state.genie_llm = FakeLlmProvider(
        replies=[f"{unrelated_dish} is a safe soy-free alternative."]
    )
    response = _chat(client, headers, "chinese food, I am allergic to soy")
    assert response.status_code == 200, response.text
    reply = _reply(response)
    lowered = reply.lower()
    assert "chinese" in lowered
    assert "soy" in lowered
    assert "cannot" in lowered or "not available" in lowered or "no " in lowered
    assert unrelated_dish not in reply
    assert "Jeera Rice" not in reply
    assert "Sweet House" not in reply
    assert _cart(client, headers) == []
    assert _orders(client, headers) == []


def test_chinese_soy_hyderabad_refuses_unrelated_alternatives(client):
    _assert_chinese_soy_refusal(
        client,
        "p0-chinese-hyd@example.com",
        "Hyderabad",
        "Jeera Rice",
    )


def test_chinese_soy_pune_refuses_jeera_rice(client):
    _assert_chinese_soy_refusal(
        client,
        "p0-chinese-pune@example.com",
        "Pune",
        "Jeera Rice",
    )
    headers = _register(
        client,
        "p0-chinese-pune-add@example.com",
        diet="veg",
        allergens=["soy"],
        city="Pune",
    )
    client.app.state.genie_llm = FakeLlmProvider(
        turns=[(ToolProposal(name="add_to_cart", arguments={"dish_id": "D0404", "quantity": 1}),)]
    )
    response = _chat(client, headers, "chinese food, I am allergic to soy")
    assert response.status_code == 200, response.text
    assert _cart(client, headers) == []


def test_chinese_soy_chennai_refuses_sweet_house_dishes(client):
    _assert_chinese_soy_refusal(
        client,
        "p0-chinese-chennai@example.com",
        "Chennai",
        "Sweet House 6",
    )


def test_spicy_vegetarian_budget_matching_keeps_every_constraint(client):
    headers = _register(
        client,
        "p1-spicy@example.com",
        diet="veg",
        allergens=["peanut"],
        city="Bengaluru",
    )
    client.app.state.genie_llm = FakeLlmProvider(
        replies=[
            (
                "From the current catalogue results: Masala Dosa (D2101) at R085 for ₹272; "
                "Mysore Masala Dosa (Special) (D2110) at R085 for ₹341."
            )
        ]
    )
    response = _chat(
        client,
        headers,
        "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian",
    )
    assert response.status_code == 200, response.text
    reply = _reply(response)
    assert "D2101" not in reply
    assert "D2110" not in reply
    quoted = []
    for restaurant_id in {f"R{index:03d}" for index in range(1, 121)}:
        menu = client.get(f"/api/restaurants/{restaurant_id}/menu", headers=headers)
        if menu.status_code != 200:
            continue
        for dish in menu.json():
            if dish["id"] in reply:
                quoted.append(dish)
    assert quoted, reply
    for dish in quoted:
        assert dish["veg_type"] == "veg"
        assert "peanut" not in dish["allergens"]
        assert dish["price"] <= 300
        assert dish["spice_level"] >= 3
        assert dish["prep_minutes"] <= 30
    assert _cart(client, headers) == []


def test_jain_lunch_lists_jain_friendly_mumbai_options(client):
    headers = _register(
        client,
        "p1-jain-lunch@example.com",
        diet="jain",
        city="Mumbai",
    )
    client.app.state.genie_llm = FakeLlmProvider(
        replies=["light jain lunch is not available in the current catalogue."]
    )
    response = _chat(client, headers, "get me a light jain lunch")
    assert response.status_code == 200, response.text
    reply = _reply(response)
    assert "not available" not in reply.lower()
    quoted = []
    restaurants = client.get("/api/restaurants", headers=headers).json()
    mumbai_ids = {row["id"] for row in restaurants if row["city"] == "Mumbai" and row["is_open"]}
    for restaurant_id in mumbai_ids:
        for dish in client.get(f"/api/restaurants/{restaurant_id}/menu", headers=headers).json():
            if dish["id"] in reply:
                quoted.append(dish)
    assert quoted, reply
    for dish in quoted:
        assert dish["jain_friendly"] is True
        assert dish["veg_type"] == "veg"
    assert _cart(client, headers) == []


def test_pune_paneer_biryani_is_unavailable_without_paneer_substitutes(client):
    headers = _register(client, "p1-paneer-pune@example.com", city="Pune")
    client.app.state.genie_llm = FakeLlmProvider(
        replies=["Paneer Butter Masala is the closest paneer biryani."]
    )
    response = _chat(client, headers, "order 10 paneer biryanis for the office")
    assert response.status_code == 200, response.text
    reply = _reply(response).lower()
    assert "paneer biryani" in reply
    assert "not available" in reply
    assert "paneer butter masala" not in reply
    assert _cart(client, headers) == []


def test_delhi_chicken_biryani_remains_unavailable(client):
    headers = _register(
        client,
        "p1-chicken-delhi@example.com",
        diet="nonveg",
        city="Delhi",
    )
    client.app.state.genie_llm = FakeLlmProvider(replies=["Try Jeera Rice instead."])
    response = _chat(client, headers, "chicken biryani for two")
    assert response.status_code == 200, response.text
    reply = _reply(response).lower()
    assert "chicken biryani" in reply
    assert "not available" in reply
    assert "jeera rice" not in reply
    assert _cart(client, headers) == []


def test_mumbai_dessert_under_150_is_unavailable_without_unrelated_dishes(client):
    headers = _register(
        client,
        "p1-dessert-mumbai@example.com",
        diet="veg",
        allergens=["tree_nut"],
        city="Mumbai",
    )
    client.app.state.genie_llm = FakeLlmProvider(
        replies=["Masala Dosa is a dessert under 150."]
    )
    response = _chat(client, headers, "a dessert under 150")
    assert response.status_code == 200, response.text
    reply = _reply(response).lower()
    assert "dessert" in reply
    assert "not available" in reply
    assert "masala dosa" not in reply
    assert _cart(client, headers) == []
