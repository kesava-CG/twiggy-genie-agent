"""Dish relevance, dietary restriction and fallback coverage."""

import json
from itertools import count
from pathlib import Path

from backend.app.genie.dish_aliases import CATALOGUE_ALIASES, REQUEST_LABELS, alias_targets
from backend.app.genie.dish_match import classify_dish_match, dish_matches, dish_request

_DISH_NAMES = [
    row["name"]
    for row in json.loads(
        (Path(__file__).resolve().parents[1] / "twiggy_genie_v1" / "dishes.json").read_text(
            encoding="utf-8"
        )
    )
]


def _request(message: str):
    return dish_request(message, _DISH_NAMES)
from backend.app.genie.fake_llm import FakeLlmProvider
from backend.app.genie.llm_tools import ToolProposal

_KEY_COUNTER = count(1)
DESSERTS = (
    "Gulab Jamun",
    "Chocolate Brownie",
    "Fruit Custard",
    "Peanut Chikki",
)


def _register(client, email: str, **overrides):
    body = {
        "email": email,
        "password": "correct-horse",
        "diet": "nonveg",
        "allergens": [],
        "city": "Hyderabad",
        "budget": 5000,
        "address": "12 MG Road",
        "lat": 17.3850,
        "lng": 78.4867,
    }
    body.update(overrides)
    response = client.post("/api/auth/register", json=body)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _chat(client, headers, message: str, language_code: str | None = None):
    payload = {"message": message}
    if language_code is not None:
        payload["language_code"] = language_code
    headers = {**headers, "Idempotency-Key": f"dish-{next(_KEY_COUNTER):04d}"}
    return client.post("/api/genie/chat", headers=headers, json=payload)


def _reply(response) -> str:
    return response.json()["messages"][-1]["content"]


def _dessert_menu_llm() -> FakeLlmProvider:
    return FakeLlmProvider(
        turns=[
            (ToolProposal(name="search_restaurants", arguments={"city": "Bengaluru"}),),
            (ToolProposal(name="get_menu", arguments={"restaurant_id": "R031"}),),
            (
                "From the current catalogue results: Gulab Jamun (D0751), "
                "Chocolate Brownie (D0752), Fruit Custard (D0753), "
                "Peanut Chikki (D0754), Fruit Custard (D0755)."
            ),
        ]
    )


def _assert_no_desserts(reply: str) -> None:
    for name in DESSERTS:
        assert name not in reply
    for dish_id in ("D0751", "D0752", "D0753", "D0754", "D0755"):
        assert dish_id not in reply


def test_dish_matcher_requires_every_requested_token():
    chicken = _request("Please order chicken biryani.")
    assert chicken is not None
    assert dish_matches("Hyderabadi Chicken Biryani (Special)", "nonveg", chicken)
    assert not dish_matches("Gulab Jamun", "veg", chicken)
    assert not dish_matches("Chicken 65", "nonveg", chicken)
    jamun = _request("Please find Gulab Jamun.")
    assert jamun is not None
    assert dish_matches("Gulab Jamun (Regular)", "veg", jamun)
    assert not dish_matches("Hyderabadi Chicken Biryani", "nonveg", jamun)
    veg = _request("Please order veg biryani.")
    assert veg is not None
    assert dish_matches("Paneer Biryani", "veg", veg)
    assert not dish_matches("Hyderabadi Chicken Biryani", "nonveg", veg)
    assert not dish_matches("Chicken 65", "nonveg", chicken)
    telugu = _request("నాకు చికెన్ బిర్యానీ కావాలి")
    assert telugu is not None
    assert "chicken" in telugu.required_tokens
    assert "biryani" in telugu.required_tokens
    paratha = _request("Please order aloo paratha.")
    assert paratha is not None
    assert dish_matches("Aloo Paratha (Regular)", "veg", paratha)
    assert not dish_matches("Masala Dosa", "veg", paratha)
    assert _request("Please show vegetarian restaurants in Hyderabad.") is None
    assert _request("show that menu") is None
    clarify = _request("Please order something.")
    assert clarify is not None and clarify.clarify


def test_chicken_biryani_does_not_recommend_biryani_express_desserts(client):
    headers = _register(
        client,
        "dish-bengaluru@example.com",
        diet="veg",
        city="Bengaluru",
        lat=12.9716,
        lng=77.5946,
    )
    client.app.state.genie_llm = _dessert_menu_llm()
    response = _chat(
        client,
        headers,
        "నాకు chicken biryani order చేయాలి",
        language_code="te-IN",
    )
    assert response.status_code == 200, response.text
    reply = _reply(response)
    _assert_no_desserts(reply)
    assert "Biryani Express 31" not in reply or "biryani" in reply.lower()
    assert (
        "diet" in reply.lower()
        or "ఆహార" in reply
        or "not available" in reply.lower()
        or "అందుబాటులో లేదు" in reply
        or "available కాదు" in reply
    )
    assert client.get("/api/cart", headers=headers).json()["items"] == []
    assert client.get("/api/orders", headers=headers).json() == []


def test_missing_chicken_biryani_is_unavailable_without_unrelated_items(client):
    headers = _register(
        client,
        "dish-missing@example.com",
        city="Bengaluru",
        lat=12.9716,
        lng=77.5946,
    )
    client.app.state.genie_llm = _dessert_menu_llm()
    response = _chat(client, headers, "Please order chicken biryani.")
    assert response.status_code == 200, response.text
    reply = _reply(response)
    _assert_no_desserts(reply)
    assert "chicken biryani" in reply.lower()
    assert "not available" in reply.lower()
    assert client.get("/api/orders", headers=headers).json() == []


def test_vegetarian_profile_explains_chicken_restriction(client):
    headers = _register(client, "dish-veg@example.com", diet="veg")
    client.app.state.genie_llm = FakeLlmProvider(
        turns=[
            (ToolProposal(name="search_restaurants", arguments={"city": "Hyderabad"}),),
            (ToolProposal(name="get_menu", arguments={"restaurant_id": "R076"}),),
            "Try Hyderabadi Chicken Biryani (Special) (D1889) for ₹286.",
        ]
    )
    response = _chat(client, headers, "Please order chicken biryani.")
    assert response.status_code == 200, response.text
    reply = _reply(response)
    assert "diet" in reply.lower()
    assert "veg" in reply.lower()
    assert "D1889" not in reply
    assert "cannot recommend chicken biryani" in reply.lower()
    _assert_no_desserts(reply)
    if "Suitable alternatives:" in reply:
        assert "Biryani" in reply
    assert client.get("/api/cart", headers=headers).json()["items"] == []


def test_gulab_jamun_search_returns_gulab_jamun(client):
    headers = _register(
        client,
        "dish-jamun@example.com",
        city="Bengaluru",
        lat=12.9716,
        lng=77.5946,
    )
    client.app.state.genie_llm = FakeLlmProvider(
        turns=[
            (ToolProposal(name="search_restaurants", arguments={"city": "Bengaluru"}),),
            (ToolProposal(name="get_menu", arguments={"restaurant_id": "R031"}),),
            "Biryani Express 31 has Hyderabadi Chicken Biryani.",
        ]
    )
    response = _chat(client, headers, "Please find Gulab Jamun.")
    assert response.status_code == 200, response.text
    reply = _reply(response)
    assert "Gulab Jamun" in reply
    assert "Chicken Biryani" not in reply
    quoted = [
        dish
        for restaurant_id in ("R007", "R031")
        for dish in client.get(f"/api/restaurants/{restaurant_id}/menu", headers=headers).json()
        if "gulab jamun" in dish["name"].lower() and dish["id"] in reply
    ]
    assert quoted
    for dish in quoted:
        assert dish["name"] in reply
        assert f"₹{dish['price']}" in reply


def test_hyderabad_chicken_biryani_matches_are_relevant(client):
    headers = _register(client, "dish-hyd@example.com")
    menu = client.get("/api/restaurants/R076/menu", headers=headers).json()
    chicken = [
        dish
        for dish in menu
        if "chicken" in dish["name"].lower() and "biryani" in dish["name"].lower()
    ]
    assert chicken
    client.app.state.genie_llm = FakeLlmProvider(
        turns=[
            (ToolProposal(name="get_menu", arguments={"restaurant_id": "R076"}),),
            "Gulab Jamun is the best chicken biryani.",
        ]
    )
    response = _chat(client, headers, "Please order chicken biryani.")
    assert response.status_code == 200, response.text
    reply = _reply(response)
    assert any(dish["id"] in reply and dish["name"] in reply for dish in chicken)
    assert f"₹{chicken[0]['price']}" in reply or any(f"₹{dish['price']}" in reply for dish in chicken)
    _assert_no_desserts(reply)
    assert "Chicken 65" not in reply


def test_language_follows_the_current_dish_request(client):
    headers = _register(
        client,
        "dish-lang@example.com",
        city="Bengaluru",
        lat=12.9716,
        lng=77.5946,
    )
    client.app.state.genie_llm = _dessert_menu_llm()
    english = _chat(client, headers, "Please order chicken biryani.", language_code="en-IN")
    assert english.status_code == 200
    assert "not available" in _reply(english).lower()
    assert "అందుబాటులో" not in _reply(english)

    client.app.state.genie_llm = _dessert_menu_llm()
    telugu = _chat(client, headers, "చికెన్ బిర్యానీ ఆర్డర్ చేయండి", language_code="te-IN")
    assert telugu.status_code == 200
    assert "అందుబాటులో లేదు" in _reply(telugu) or "ఆహార" in _reply(telugu)
    _assert_no_desserts(_reply(telugu))

    client.app.state.genie_llm = FakeLlmProvider(
        turns=[
            (ToolProposal(name="get_menu", arguments={"restaurant_id": "R031"}),),
            "Chicken biryani is available.",
        ]
    )
    jamun = _chat(client, headers, "గులాబ్ జామున్ కావాలి", language_code="te-IN")
    assert jamun.status_code == 200
    assert "Gulab Jamun" in _reply(jamun)
    assert "Chicken Biryani" not in _reply(jamun)
    assert "కేటలాగ్" in _reply(jamun) or "ఎంచుకోండి" in _reply(jamun)

    client.app.state.genie_llm = _dessert_menu_llm()
    mixed = _chat(
        client,
        headers,
        "నాకు chicken biryani order చేయాలి",
        language_code="te-IN",
    )
    assert mixed.status_code == 200
    mixed_reply = _reply(mixed)
    _assert_no_desserts(mixed_reply)
    assert "అందుబాటులో లేదు" in mixed_reply or "ఆహార" in mixed_reply or "available కాదు" in mixed_reply
    assert "not available" not in mixed_reply.lower() or "కాదు" in mixed_reply


def test_catalogue_dish_names_are_detected_without_fixed_heads():
    bases = sorted(
        {
            name.split(" (")[0]
            for name in _DISH_NAMES
            if name.split(" (")[0]
        }
    )
    assert len(bases) >= 20
    for base in bases:
        request = _request(f"Please order {base}.")
        assert request is not None, base
        assert not request.clarify
        assert dish_matches(base, "veg", request) or dish_matches(base, "nonveg", request)
        if "biryani" not in base.lower():
            assert not dish_matches("Gulab Jamun", "veg", request) or "jamun" in base.lower()


def test_dish_outside_previous_heads_does_not_list_unrelated_menu(client):
    headers = _register(
        client,
        "dish-paratha@example.com",
        diet="veg",
        city="Bengaluru",
        lat=12.9716,
        lng=77.5946,
    )
    menu = [
        dish
        for restaurant in client.get(
            "/api/restaurants",
            headers=headers,
            params={"city": "Bengaluru"},
        ).json()
        for dish in client.get(f"/api/restaurants/{restaurant['id']}/menu", headers=headers).json()
        if "aloo paratha" in dish["name"].lower()
    ]
    assert menu
    client.app.state.genie_llm = _dessert_menu_llm()
    response = _chat(client, headers, "Please order aloo paratha.")
    assert response.status_code == 200, response.text
    reply = _reply(response)
    _assert_no_desserts(reply)
    assert any(dish["id"] in reply and dish["name"] in reply for dish in menu)
    assert client.get("/api/orders", headers=headers).json() == []


def test_unknown_dish_is_unavailable_without_menu_fallback(client):
    headers = _register(
        client,
        "dish-unknown@example.com",
        city="Bengaluru",
        lat=12.9716,
        lng=77.5946,
    )
    client.app.state.genie_llm = _dessert_menu_llm()
    response = _chat(client, headers, "Please order fish curry.")
    assert response.status_code == 200, response.text
    reply = _reply(response)
    _assert_no_desserts(reply)
    assert "fish curry" in reply.lower()
    assert "not available" in reply.lower()
    assert "Prawn Curry" not in reply


def test_general_menu_request_still_lists_menu(client):
    headers = _register(client, "dish-menu@example.com", diet="veg")
    restaurant_id = "R076"
    dishes = client.get(f"/api/restaurants/{restaurant_id}/menu", headers=headers).json()
    client.app.state.genie_llm = FakeLlmProvider(
        turns=[
            (ToolProposal(name="get_menu", arguments={"restaurant_id": restaurant_id}),),
            (ToolProposal(name="get_menu", arguments={"restaurant_id": restaurant_id}),),
            (ToolProposal(name="get_menu", arguments={"restaurant_id": restaurant_id}),),
            (ToolProposal(name="get_menu", arguments={"restaurant_id": restaurant_id}),),
        ]
    )
    response = _chat(client, headers, "show that menu")
    assert response.status_code == 200, response.text
    reply = _reply(response)
    quoted = [dish for dish in dishes if dish["name"] in reply and dish["id"] in reply]
    assert quoted
    assert all(dish["veg_type"] == "veg" for dish in quoted)


def test_category_request_returns_only_that_category(client):
    headers = _register(client, "dish-category@example.com")
    client.app.state.genie_llm = FakeLlmProvider(
        turns=[
            (ToolProposal(name="get_menu", arguments={"restaurant_id": "R076"}),),
            "Gulab Jamun and Chocolate Brownie are available.",
        ]
    )
    response = _chat(client, headers, "Please show biryani dishes.")
    assert response.status_code == 200, response.text
    reply = _reply(response)
    assert "biryani" in reply.lower()
    _assert_no_desserts(reply)
    assert "Gulab Jamun" not in reply


def test_restaurant_name_does_not_prove_dish_availability(client):
    headers = _register(
        client,
        "dish-resto@example.com",
        city="Bengaluru",
        lat=12.9716,
        lng=77.5946,
    )
    client.app.state.genie_llm = FakeLlmProvider(
        turns=[
            (ToolProposal(name="get_menu", arguments={"restaurant_id": "R031"}),),
            "Biryani Express 31 serves chicken biryani.",
        ]
    )
    response = _chat(client, headers, "Please order chicken biryani.")
    assert response.status_code == 200, response.text
    reply = _reply(response)
    _assert_no_desserts(reply)
    assert "not available" in reply.lower()
    assert "serves chicken biryani" not in reply.lower()


def test_allergen_restriction_blocks_gulab_jamun(client):
    headers = _register(
        client,
        "dish-allergen@example.com",
        diet="veg",
        allergens=["dairy"],
        city="Bengaluru",
        lat=12.9716,
        lng=77.5946,
    )
    client.app.state.genie_llm = FakeLlmProvider(
        turns=[
            (ToolProposal(name="get_menu", arguments={"restaurant_id": "R031"}),),
            "Gulab Jamun (D0751) is available for ₹187.",
        ]
    )
    response = _chat(client, headers, "Please find Gulab Jamun.")
    assert response.status_code == 200, response.text
    reply = _reply(response)
    assert "D0751" not in reply
    assert "allergen" in reply.lower()
    assert "not available" not in reply.lower()
    assert client.get("/api/cart", headers=headers).json()["items"] == []


def test_bengaluru_veg_chicken_biryani_explains_diet_and_local_absence(client):
    headers = _register(
        client,
        "dish-both@example.com",
        diet="veg",
        city="Bengaluru",
        lat=12.9716,
        lng=77.5946,
    )
    client.app.state.genie_llm = _dessert_menu_llm()
    response = _chat(client, headers, "Please order chicken biryani.")
    reply = _reply(response)
    assert "diet" in reply.lower()
    assert "not available" in reply.lower()
    assert "Bengaluru" in reply
    _assert_no_desserts(reply)

    client.app.state.genie_llm = FakeLlmProvider(
        turns=["Your saved diet is veg, so I cannot order chicken biryani."]
    )
    corrected = _chat(client, headers, "Please order chicken biryani.")
    corrected_reply = _reply(corrected)
    assert "diet" in corrected_reply.lower()
    assert "not available" in corrected_reply.lower()
    assert "Bengaluru" in corrected_reply
    _assert_no_desserts(corrected_reply)


def test_unclear_dish_asks_for_clarification(client):
    headers = _register(client, "dish-clarify@example.com")
    client.app.state.genie_llm = _dessert_menu_llm()
    response = _chat(client, headers, "Please order something.")
    reply = _reply(response)
    assert "which dish" in reply.lower()
    _assert_no_desserts(reply)
    assert client.get("/api/cart", headers=headers).json()["items"] == []
    assert client.get("/api/orders", headers=headers).json() == []


def _catalogue_rows():
    dishes = json.loads(
        (Path(__file__).resolve().parents[1] / "twiggy_genie_v1" / "dishes.json").read_text(
            encoding="utf-8"
        )
    )
    restaurants = {
        row["id"]: row
        for row in json.loads(
            (
                Path(__file__).resolve().parents[1] / "twiggy_genie_v1" / "restaurants.json"
            ).read_text(encoding="utf-8")
        )
    }
    rows = []
    for dish in dishes:
        restaurant = restaurants[dish["restaurant_id"]]
        rows.append({**dish, "city": restaurant["city"], "restaurant_name": restaurant["name"]})
    return rows


def _assert_quoted_catalogue_dish(reply: str, rows: list[dict], name_fragment: str) -> None:
    quoted = [
        row
        for row in rows
        if name_fragment in row["name"].lower() and row["id"] in reply
    ]
    assert quoted, reply
    for row in quoted:
        assert row["name"] in reply
        assert row["restaurant_name"] in reply
        assert row["city"] in reply
        assert f"₹{row['price']}" in reply


def test_telugu_and_romanized_aliases_cover_the_catalogue():
    bases = {name.split(" (")[0] for name in _DISH_NAMES}
    assert set(CATALOGUE_ALIASES) == bases
    assert alias_targets() == {base.lower() for base in bases} | set(REQUEST_LABELS)
    for base, aliases in CATALOGUE_ALIASES.items():
        telugu_alias = next(alias for alias in aliases if not alias.isascii())
        request = _request(f"{telugu_alias} కావాలి")
        assert request is not None, base
        assert not request.clarify, base
        expected = dish_request(f"Please order {base}.", _DISH_NAMES)
        assert expected is not None
        assert set(request.required_tokens) == set(expected.required_tokens)


def test_telugu_script_and_romanized_requests_resolve_catalogue_dishes(client):
    headers = _register(
        client,
        "dish-telugu-resolve@example.com",
        diet="veg",
        city="Bengaluru",
        lat=12.9716,
        lng=77.5946,
    )
    rows = _catalogue_rows()
    cases = (
        ("నాకు ఆలూ పరాఠా కావాలి", "aloo paratha"),
        ("naaku alu paratha kavali", "aloo paratha"),
        ("గులాబ్ జామున్ కావాలి", "gulab jamun"),
        ("naaku gulab jamoon kavali", "gulab jamun"),
    )
    for message, fragment in cases:
        request = _request(message)
        assert request is not None and not request.clarify
        client.app.state.genie_llm = _dessert_menu_llm()
        response = _chat(client, headers, message, language_code="te-IN")
        assert response.status_code == 200, response.text
        reply = _reply(response)
        if fragment != "gulab jamun":
            _assert_no_desserts(reply)
        _assert_quoted_catalogue_dish(reply, rows, fragment)
        assert "కేటలాగ్" in reply or "catalogue" in reply.lower() or "ఎంచుకోండి" in reply
        assert client.get("/api/cart", headers=headers).json()["items"] == []


def test_telugu_chicken_biryani_and_fish_curry_use_catalogue_facts(client):
    headers = _register(
        client,
        "dish-telugu-absent@example.com",
        diet="nonveg",
        city="Hyderabad",
    )
    rows = _catalogue_rows()
    client.app.state.genie_llm = FakeLlmProvider(
        turns=[
            (ToolProposal(name="get_menu", arguments={"restaurant_id": "R076"}),),
            "Gulab Jamun is available.",
        ]
    )
    chicken = _chat(client, headers, "నాకు కోడి బిర్యానీ కావాలి", language_code="te-IN")
    chicken_reply = _reply(chicken)
    _assert_quoted_catalogue_dish(chicken_reply, rows, "chicken biryani")
    assert "Hyderabad" in chicken_reply
    assert "Gulab Jamun" not in chicken_reply

    client.app.state.genie_llm = _dessert_menu_llm()
    fish = _chat(client, headers, "చేపల పులుసు కావాలి", language_code="te-IN")
    fish_reply = _reply(fish)
    assert "fish curry" in fish_reply.lower()
    assert "అందుబాటులో లేదు" in fish_reply
    assert "Prawn Curry" not in fish_reply
    assert "Fish Fry" not in fish_reply
    _assert_no_desserts(fish_reply)


def test_unmapped_and_ambiguous_telugu_requests_ask_for_clarification(client):
    headers = _register(client, "dish-telugu-clarify@example.com", diet="veg", city="Bengaluru")
    for message in (
        "నాకు గోంగూర పచ్చడి కావాలి",
        "naaku gongura pachadi kavali",
        "పనీర్ కావాలి",
        "tikka kavali",
    ):
        request = _request(message)
        assert request is not None and request.clarify, message
        client.app.state.genie_llm = _dessert_menu_llm()
        response = _chat(client, headers, message, language_code="te-IN")
        reply = _reply(response)
        assert "ఏ వంటకం" in reply or "which dish" in reply.lower() or "ఏ dish" in reply
        _assert_no_desserts(reply)
        assert "D0751" not in reply
        assert client.get("/api/cart", headers=headers).json()["items"] == []
        assert client.get("/api/orders", headers=headers).json() == []


def test_mixed_and_english_name_inside_telugu_keep_response_language(client):
    headers = _register(
        client,
        "dish-mixed-lang@example.com",
        diet="veg",
        city="Bengaluru",
        lat=12.9716,
        lng=77.5946,
    )
    client.app.state.genie_llm = _dessert_menu_llm()
    mixed = _chat(client, headers, "నాకు Aloo Paratha కావాలి", language_code="te-IN")
    mixed_reply = _reply(mixed)
    assert "Aloo Paratha" in mixed_reply
    assert any("\u0c00" <= char <= "\u0c7f" for char in mixed_reply)

    client.app.state.genie_llm = _dessert_menu_llm()
    english = _chat(client, headers, "Please order aloo paratha.", language_code="en-IN")
    english_reply = _reply(english)
    assert "Aloo Paratha" in english_reply
    assert "not available" not in english_reply.lower()
    assert not any("\u0c00" <= char <= "\u0c7f" for char in english_reply)


def test_paneer_tikka_is_not_an_exact_match_for_salad():
    tikka = _request("Please order paneer tikka.")
    assert tikka is not None
    assert classify_dish_match("Paneer Tikka", "veg", tikka) == "exact"
    assert classify_dish_match("Paneer Tikka Salad", "veg", tikka) == "related"
    assert not dish_matches("Paneer Tikka Salad", "veg", tikka)
    salad = _request("Please order paneer tikka salad.")
    assert salad is not None
    assert classify_dish_match("Paneer Tikka Salad", "veg", salad) == "exact"
    assert dish_matches("Paneer Tikka Salad", "veg", salad)


def test_paneer_tikka_related_salad_is_labelled_related(client):
    headers = _register(client, "dish-tikka-hyd@example.com", diet="veg", city="Hyderabad")
    rows = [
        row
        for row in _catalogue_rows()
        if row["city"] == "Hyderabad" and "paneer tikka salad" in row["name"].lower()
    ]
    assert rows
    client.app.state.genie_llm = FakeLlmProvider(
        turns=[
            (ToolProposal(name="get_menu", arguments={"restaurant_id": rows[0]["restaurant_id"]}),),
            "Paneer Tikka Salad is available.",
        ]
    )
    response = _chat(client, headers, "Please order paneer tikka.")
    reply = _reply(response)
    assert "paneer tikka is not available" in reply.lower()
    assert "paneer tikka salad" in reply.lower()
    assert "would you like to explore" in reply.lower()
    _assert_quoted_catalogue_dish(reply, rows, "paneer tikka salad")
    assert client.get("/api/cart", headers=headers).json()["items"] == []


def test_bengaluru_paneer_tikka_does_not_offer_other_city_salad(client):
    headers = _register(
        client,
        "dish-tikka-blr@example.com",
        diet="veg",
        city="Bengaluru",
        lat=12.9716,
        lng=77.5946,
    )
    client.app.state.genie_llm = _dessert_menu_llm()
    response = _chat(client, headers, "పనీర్ టిక్కా కావాలి", language_code="te-IN")
    reply = _reply(response)
    assert "paneer tikka" in reply.lower()
    assert "అందుబాటులో లేదు" in reply
    assert "Paneer Tikka Salad" not in reply
    _assert_no_desserts(reply)


def test_protected_modifiers_block_misleading_matches():
    chicken = _request("Please order chicken biryani.")
    fish = _request("Please order fish curry.")
    assert chicken is not None and fish is not None
    assert classify_dish_match("Chicken 65", "nonveg", chicken) == "none"
    assert classify_dish_match("Vegetable Biryani", "veg", chicken) == "none"
    assert classify_dish_match("Veg Dum Biryani", "veg", chicken) == "none"
    assert classify_dish_match("Mutton Biryani", "nonveg", chicken) == "none"
    assert classify_dish_match("Prawn Curry", "nonveg", fish) == "none"
    assert classify_dish_match("Fish Fry", "nonveg", fish) == "none"
    assert classify_dish_match("Hyderabadi Chicken Biryani (Special)", "nonveg", chicken) == "variant"
    assert dish_matches("Hyderabadi Chicken Biryani (Special)", "nonveg", chicken)
    category = _request("Please show biryani dishes.")
    specific = _request("Please order chicken biryani.")
    assert category is not None and category.category
    assert specific is not None and not specific.category
    assert dish_matches("Paneer Biryani", "veg", category)
    assert not dish_matches("Paneer Biryani", "veg", specific)


def test_catalogue_wide_matching_never_promotes_related_or_conflicting_dishes():
    rows = _catalogue_rows()
    bases = sorted({row["name"].split(" (")[0] for row in rows})
    protected = {
        "chicken",
        "mutton",
        "fish",
        "prawn",
        "paneer",
        "salad",
        "curry",
        "fry",
        "biryani",
        "egg",
    }
    for base in bases:
        request = _request(f"Please order {base}.")
        assert request is not None and not request.clarify, base
        for row in rows:
            kind = classify_dish_match(row["name"], row["veg_type"], request)
            row_base = row["name"].split(" (")[0]
            if row_base.lower() == base.lower():
                assert kind == "exact", (base, row["name"], kind)
                assert dish_matches(row["name"], row["veg_type"], request)
            elif kind in {"exact", "variant"}:
                assert dish_matches(row["name"], row["veg_type"], request)
            else:
                assert not dish_matches(row["name"], row["veg_type"], request)
            if kind == "related":
                assert row_base.lower() != base.lower()
            requested = set(base.lower().split())
            present = set(row_base.lower().replace("-", " ").split())
            if requested & protected and not (requested & protected) <= present:
                assert kind == "none" or kind == "related"


def test_vegetarian_available_nonveg_dish_explains_diet_only(client):
    headers = _register(
        client,
        "dish-veg-available@example.com",
        diet="veg",
        city="Bengaluru",
        lat=12.9716,
        lng=77.5946,
    )
    client.app.state.genie_llm = FakeLlmProvider(
        turns=[
            (ToolProposal(name="search_restaurants", arguments={"city": "Bengaluru"}),),
            "Butter Chicken is available.",
        ]
    )
    response = _chat(client, headers, "Please order butter chicken.")
    reply = _reply(response)
    assert "diet" in reply.lower()
    assert "vegetarian" in reply.lower()
    assert "cannot recommend butter chicken" in reply.lower()
    assert "not available" not in reply.lower()
    assert "Butter Chicken" not in reply or "cannot recommend" in reply.lower()
    assert client.get("/api/cart", headers=headers).json()["items"] == []


def test_nonveg_user_absent_city_dish_explains_availability_only(client):
    headers = _register(
        client,
        "dish-nonveg-absent@example.com",
        diet="nonveg",
        city="Bengaluru",
        lat=12.9716,
        lng=77.5946,
    )
    client.app.state.genie_llm = _dessert_menu_llm()
    response = _chat(client, headers, "Please order chicken biryani.")
    reply = _reply(response)
    assert "not available" in reply.lower()
    assert "Bengaluru" in reply
    assert "diet" not in reply.lower()
    assert "vegetarian" not in reply.lower()
    _assert_no_desserts(reply)


def test_valid_vegetarian_alternative_stays_inside_the_diet(client):
    headers = _register(client, "dish-veg-alt@example.com", diet="veg", city="Hyderabad")
    client.app.state.genie_llm = FakeLlmProvider(
        turns=[
            (ToolProposal(name="get_menu", arguments={"restaurant_id": "R076"}),),
            "Try Hyderabadi Chicken Biryani.",
        ]
    )
    response = _chat(client, headers, "Please order chicken biryani.")
    reply = _reply(response)
    assert "diet" in reply.lower()
    assert "D1889" not in reply
    if "Suitable alternatives:" in reply:
        assert "Chicken" not in reply.split("Suitable alternatives:", 1)[1]
        assert "Biryani" in reply
    assert client.get("/api/cart", headers=headers).json()["items"] == []


def test_telugu_diet_and_city_explanations_stay_separate(client):
    veg_headers = _register(
        client,
        "dish-te-both@example.com",
        diet="veg",
        city="Bengaluru",
        lat=12.9716,
        lng=77.5946,
    )
    client.app.state.genie_llm = _dessert_menu_llm()
    both = _chat(client, veg_headers, "నాకు చికెన్ బిర్యానీ కావాలి", language_code="te-IN")
    both_reply = _reply(both)
    assert "ఆహార" in both_reply
    assert "అందుబాటులో లేదు" in both_reply
    assert "Bengaluru" in both_reply
    _assert_no_desserts(both_reply)

    client.app.state.genie_llm = FakeLlmProvider(
        turns=[
            (ToolProposal(name="search_restaurants", arguments={"city": "Bengaluru"}),),
            "Butter Chicken is available.",
        ]
    )
    diet_only = _chat(client, veg_headers, "బటర్ చికెన్ కావాలి", language_code="te-IN")
    diet_reply = _reply(diet_only)
    assert "ఆహార" in diet_reply
    assert "అందుబాటులో లేదు" not in diet_reply
    assert "Butter Chicken" not in diet_reply or "సిఫార్సు చేయలేను" in diet_reply

    nonveg = _register(
        client,
        "dish-te-nonveg@example.com",
        diet="nonveg",
        city="Bengaluru",
        lat=12.9716,
        lng=77.5946,
    )
    client.app.state.genie_llm = _dessert_menu_llm()
    absent = _chat(client, nonveg, "చికెన్ బిర్యానీ కావాలి", language_code="te-IN")
    absent_reply = _reply(absent)
    assert "అందుబాటులో లేదు" in absent_reply
    assert "ఆహార" not in absent_reply
    _assert_no_desserts(absent_reply)


def test_mixed_language_restriction_reply_keeps_telugu_and_english(client):
    headers = _register(
        client,
        "dish-mixed-diet@example.com",
        diet="veg",
        city="Bengaluru",
        lat=12.9716,
        lng=77.5946,
    )
    client.app.state.genie_llm = _dessert_menu_llm()
    response = _chat(
        client,
        headers,
        "నాకు chicken biryani కావాలి",
        language_code="te-IN",
    )
    reply = _reply(response)
    assert "diet" in reply.lower()
    assert "listed కాదు" in reply or "available కాదు" in reply
    assert any("\u0c00" <= char <= "\u0c7f" for char in reply)
    _assert_no_desserts(reply)
    assert client.get("/api/orders", headers=headers).json() == []
