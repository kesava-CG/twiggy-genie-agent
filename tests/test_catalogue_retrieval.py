"""Focused catalogue integrity and deterministic retrieval tests."""

from __future__ import annotations

import hashlib
from pathlib import Path

from backend.app.genie.catalogue_lookup import (
    OFFICIAL_JSON_HASHES,
    catalogue_hashes,
    load_official_catalogue_index,
    load_official_records,
    retrieve_intent,
    validate_catalogue_integrity,
)
from backend.app.genie.dish_match import (
    dish_matches,
    dish_request,
    distinctive_tokens,
    normalize_dish_text,
)
from backend.app.genie.grounding import TurnFacts, _catalogue_sources, _extra_tokens
from backend.app.genie.personalization import ProfileContext
from backend.app.genie.request_constraints import matching_dishes, parse_constraints

DATASET = Path(__file__).resolve().parents[1] / "twiggy_genie_v1"


def _catalogue():
    return load_official_catalogue_index(DATASET)


def _intents():
    _restaurants, _dishes, intents = load_official_records(DATASET)
    return {intent["id"]: intent for intent in intents}


def _profile(intent) -> ProfileContext:
    profile = intent["profile"]
    return ProfileContext(
        display_name=None,
        diet=profile["diet"],
        city=profile["city"],
        address=None,
        budget=profile.get("budget"),
        allergens=tuple(profile.get("allergens") or ()),
    )


def _matches(intent_id: int):
    catalogue = _catalogue()
    intent = _intents()[intent_id]
    profile = _profile(intent)
    constraints = parse_constraints(intent["text"], catalogue, profile)
    return catalogue, intent, matching_dishes(
        constraints, catalogue, profile, intent["text"], limit=None
    )


def test_dataset_integrity_and_unique_ids():
    integrity = validate_catalogue_integrity(DATASET)
    assert integrity["ok"], integrity["issues"]
    restaurants, dishes, _intents_payload = load_official_records(DATASET)
    restaurant_ids = [row.id for row in restaurants]
    dish_ids = [row.id for row in dishes]
    assert len(restaurant_ids) == len(set(restaurant_ids)) == 120
    assert len(dish_ids) == len(set(dish_ids)) == 3000
    known = set(restaurant_ids)
    assert {dish.restaurant_id for dish in dishes} <= known
    counts = {}
    for dish in dishes:
        counts[dish.restaurant_id] = counts.get(dish.restaurant_id, 0) + 1
    assert set(counts.values()) == {25}


def test_original_dataset_hashes_are_preserved():
    hashes = catalogue_hashes(DATASET)
    for name, expected in OFFICIAL_JSON_HASHES.items():
        assert hashes[name] == expected
        digest = hashlib.sha256((DATASET / name).read_bytes()).hexdigest().upper()
        assert digest == expected


def test_city_and_cuisine_indexes():
    catalogue = _catalogue()
    bengaluru = catalogue.dish_ids_by_city["Bengaluru"]
    assert bengaluru
    assert all(catalogue.dishes_by_id[dish_id].city == "Bengaluru" for dish_id in bengaluru)
    chinese = catalogue.dish_ids_by_cuisine["chinese"]
    assert chinese
    assert all(catalogue.dishes_by_id[dish_id].cuisine == "Chinese" for dish_id in chinese)
    restaurant = catalogue.restaurants_by_id["R001"]
    assert restaurant.city == "Bengaluru"
    assert catalogue.dish_ids_by_restaurant["R001"]


def test_dish_name_normalization_and_aliases():
    catalogue = _catalogue()
    assert normalize_dish_text("Chicken Biriyani") == "chicken biryani"
    alias_ids = catalogue.dish_ids_by_alias["chicken biryani"]
    assert alias_ids
    request = dish_request("chicken biryani", catalogue.dish_name_list)
    assert request is not None
    for dish_id in alias_ids:
        dish = catalogue.dishes_by_id[dish_id]
        assert dish_matches(dish.name, dish.veg_type, request)
        assert "chicken" in dish.name.lower()
        assert "biryani" in dish.name.lower()
    paneer_ids = catalogue.dish_ids_by_alias["paneer biryani"]
    assert paneer_ids
    assert all("paneer butter masala" not in catalogue.dishes_by_id[dish_id].name.lower() for dish_id in paneer_ids)


def test_jain_vegetarian_and_gluten_free_filters():
    catalogue = _catalogue()
    assert catalogue.jain_dish_ids
    assert all(catalogue.dishes_by_id[dish_id].jain_friendly for dish_id in catalogue.jain_dish_ids)
    assert all(catalogue.dishes_by_id[dish_id].veg_type == "veg" for dish_id in catalogue.jain_dish_ids)
    _catalogue_index, _intent, jain_lunch = _matches(2)
    assert jain_lunch
    assert all(dish.jain_friendly and dish.city == "Mumbai" and dish.restaurant_open for dish in jain_lunch)
    _catalogue_index, _intent, jain_gf = _matches(9)
    assert jain_gf
    assert all(dish.jain_friendly and "gluten" not in dish.allergens for dish in jain_gf)


def test_allergen_price_closed_and_prep_filters():
    catalogue = _catalogue()
    peanut_ids = set(catalogue.dish_ids_by_allergen["peanut"])
    _catalogue_index, _intent, spicy = _matches(1)
    assert spicy
    for dish in spicy:
        assert dish.city == "Bengaluru"
        assert dish.restaurant_open
        assert dish.veg_type == "veg"
        assert dish.dish_id not in peanut_ids
        assert "peanut" not in dish.allergens
        assert dish.spice_level >= 3
        assert dish.price <= 300
        assert dish.prep_minutes <= 30
    closed = set(catalogue.closed_restaurant_ids)
    _catalogue_index, _intent, dairy_free = _matches(7)
    assert dairy_free
    assert all(dish.restaurant_id not in closed for dish in dairy_free)
    assert all("dairy" not in dish.allergens and dish.veg_type == "veg" for dish in dairy_free)
    assert all(dish.price <= 350 for dish in dairy_free)


def test_combined_constraints_and_quantity_totals():
    _catalogue_index, intent, dishes = _matches(8)
    assert dishes
    assert parse_constraints(intent["text"], _catalogue_index, _profile(intent)).quantity == 2
    assert all("chicken" in dish.name.lower() and "biryani" in dish.name.lower() for dish in dishes)
    assert all(dish.city == "Mumbai" and dish.restaurant_open for dish in dishes)
    _catalogue_index, intent, hyderabad = _matches(22)
    assert hyderabad
    assert parse_constraints(intent["text"], _catalogue_index, _profile(intent)).quantity == 2
    _catalogue_index, _intent, desserts = _matches(13)
    assert desserts
    for dish in desserts:
        assert dish.city == "Bengaluru"
        assert dish.price <= 150
        assert "tree_nut" not in dish.allergens
        assert dish.cuisine == "Desserts" or any(
            name in dish.name.lower()
            for name in ("gulab jamun", "chocolate brownie", "fruit custard", "peanut chikki", "rasmalai")
        )


def test_unavailable_results_and_no_unrelated_substitution():
    catalogue = _catalogue()
    intents = _intents()
    paneer = retrieve_intent(intents[5], catalogue)
    assert paneer["catalogue_outcome"] == "Unavailable"
    assert paneer["matching_dishes"] == []
    assert "paneer biryani" in paneer["unavailable_reason"].lower()
    _catalogue_index, _intent, pune_matches = _matches(5)
    assert pune_matches == []
    butter = [
        dish
        for dish in catalogue.dishes
        if dish.city == "Pune" and dish.name == "Paneer Butter Masala" and dish.restaurant_open
    ]
    assert butter
    missing = retrieve_intent(intents[6], catalogue)
    assert missing["catalogue_outcome"] == "Unavailable"
    assert missing["matching_restaurants"] == []
    assert missing["matching_dishes"] == []
    assert "spice house 7" not in catalogue.restaurant_names
    delhi = retrieve_intent(intents[15], catalogue)
    assert delhi["catalogue_outcome"] == "Unavailable"
    assert delhi["matching_dishes"] == []
    mumbai_dessert = retrieve_intent(intents[20], catalogue)
    assert mumbai_dessert["catalogue_outcome"] == "Unavailable"
    assert mumbai_dessert["matching_dishes"] == []
    soy = retrieve_intent(intents[10], catalogue)
    assert soy["matching_dishes"] == []
    for intent_id in (17, 24):
        result = retrieve_intent(intents[intent_id], catalogue)
        assert result["matching_dishes"] == []
        assert result["retrieval_result"] == "PASS"


def test_hyderabad_d1889_stays_discoverable_when_an_out_of_city_restaurant_is_named():
    catalogue = _catalogue()
    dish = catalogue.dishes_by_id["D1889"]
    restaurant = catalogue.restaurants_by_id["R076"]
    chaat_hub = catalogue.restaurants_by_id["R001"]
    assert dish.name == "Hyderabadi Chicken Biryani (Special)"
    assert dish.restaurant_id == "R076"
    assert dish.city == "Hyderabad"
    assert dish.price == 286
    assert restaurant.city == "Hyderabad"
    assert chaat_hub.name == "Chaat Hub 1"
    assert chaat_hub.city == "Bengaluru"
    assert "chaat hub 1" in catalogue.restaurant_names

    message = "Is that biryani available at Chaat Hub 1?"
    request = dish_request(
        message,
        catalogue.dish_name_list,
        list(catalogue.restaurant_names),
    )
    assert request is not None
    assert request.required_tokens == ("biryani",)
    assert "chaat" not in request.required_tokens

    hyderabad = [item for item in catalogue.dishes if item.city == "Hyderabad"]
    extra = distinctive_tokens(
        message,
        [item.name for item in hyderabad],
        request,
        [row.name for row in catalogue.restaurants_by_id.values()],
    )
    assert "chaat" not in extra
    assert dish_matches(dish.name, dish.veg_type, request, extra)

    city_sources = _catalogue_sources(TurnFacts(), catalogue, "Hyderabad")
    assert city_sources
    assert all(item.city == "Hyderabad" for item in city_sources)
    assert all(item.restaurant_id != "R001" for item in city_sources)
    grounded_extra = _extra_tokens(message, request, city_sources, catalogue)
    assert "chaat" not in grounded_extra
    assert dish_matches(dish.name, dish.veg_type, request, grounded_extra)


def test_genuine_chaat_dish_tokens_still_match_hyderabad_chaat():
    catalogue = _catalogue()
    message = "Please order Sprouts Chaat."
    request = dish_request(
        message,
        catalogue.dish_name_list,
        list(catalogue.restaurant_names),
    )
    assert request is not None
    assert "chaat" in request.required_tokens
    hyderabad_chaat = [
        dish
        for dish in catalogue.dishes
        if dish.city == "Hyderabad" and dish.name == "Sprouts Chaat" and dish.restaurant_open
    ]
    assert hyderabad_chaat
    extra = distinctive_tokens(
        message,
        [dish.name for dish in catalogue.dishes if dish.city == "Hyderabad"],
        request,
        [row.name for row in catalogue.restaurants_by_id.values()],
    )
    assert all(dish_matches(dish.name, dish.veg_type, request, extra) for dish in hyderabad_chaat)
    biryani = catalogue.dishes_by_id["D1889"]
    assert not dish_matches(biryani.name, biryani.veg_type, request, extra)


def test_official_intents_1_to_25_retrieval_pass():
    catalogue = _catalogue()
    intents = _intents()
    for intent_id in range(1, 26):
        result = retrieve_intent(intents[intent_id], catalogue)
        assert result["retrieval_result"] == "PASS", result
        if result["catalogue_outcome"] == "Available":
            assert result["matching_dishes"]
            for dish_id in result["matching_dishes"]:
                dish = catalogue.dishes_by_id[dish_id]
                assert dish.city == result["city"]
                assert dish.restaurant_open
                assert not (set(result["allergen_restrictions"]) & set(dish.allergens))
        if result["catalogue_outcome"] == "Unavailable":
            assert result["matching_dishes"] == []
            assert result["unavailable_reason"]
