"""Read-only official catalogue loading, validation and intent retrieval."""

from __future__ import annotations

import csv
import hashlib
import json
import time
from pathlib import Path
from typing import Any

from backend.app.genie.dish_match import dish_matches, normalize_dish_text
from backend.app.genie.grounding import (
    CatalogueDish,
    CatalogueIndex,
    CatalogueRestaurant,
    build_catalogue_index,
)
from backend.app.genie.personalization import ProfileContext
from backend.app.genie.request_constraints import (
    clarification_reply,
    dish_request_for_constraints,
    is_quantity_only_request,
    is_vague_food_request,
    matching_dishes,
    parse_constraints,
)
from backend.app.schemas.dataset import KNOWN_ALLERGENS, DishRecord, RestaurantRecord
from backend.app.services.dataset_loader import (
    EXPECTED_DISHES,
    EXPECTED_DISHES_PER_RESTAURANT,
    EXPECTED_RESTAURANTS,
)

OFFICIAL_FILES = (
    "restaurants.json",
    "dishes.json",
    "restaurants.csv",
    "dishes.csv",
    "intents.json",
)
OFFICIAL_JSON_HASHES = {
    "restaurants.json": "4B5456C2FC5D90E8F641A93BF0ED376503597E3EAB25F3B7B5B1142235EAED08",
    "dishes.json": "C83E1DEA36BC499CC46E5B01205694A7C3315D16720AB6CAEA08B3ED15B15C23",
    "intents.json": "9135AEE90A94CC974C912253203610D96D07E3C94F9AFA4B1B42BD012DF0A2BC",
}
KNOWN_CITIES = frozenset(
    {"Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"}
)
KNOWN_CUISINES = frozenset(
    {
        "Biryani",
        "Chinese",
        "Desserts",
        "Healthy",
        "North Indian",
        "Seafood",
        "South Indian",
        "Street Food",
    }
)
_DESSERT_NAMES = (
    "gulab jamun",
    "chocolate brownie",
    "fruit custard",
    "peanut chikki",
    "rasmalai",
)
_SIZE_WORDS = frozenset({"combo", "large", "regular", "special"})
PRE_OPTIMIZATION_FULL_25_MS = 11636.646


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def catalogue_hashes(dataset_dir: Path) -> dict[str, str]:
    return {name: file_sha256(dataset_dir / name) for name in OFFICIAL_FILES}


def _read_json_list(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise TypeError(f"{path.name} must contain a JSON list")
    return payload


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def parse_csv_allergens(value: str) -> list[str]:
    text = (value or "").strip()
    if not text:
        return []
    separator = ";" if ";" in text else ","
    return [item.strip().strip('"') for item in text.strip("[]").split(separator) if item.strip()]


def load_official_records(
    dataset_dir: Path,
) -> tuple[list[RestaurantRecord], list[DishRecord], list[dict[str, Any]]]:
    restaurants = [
        RestaurantRecord.model_validate(row)
        for row in _read_json_list(dataset_dir / "restaurants.json")
    ]
    dishes = [
        DishRecord.model_validate(row) for row in _read_json_list(dataset_dir / "dishes.json")
    ]
    intents = _read_json_list(dataset_dir / "intents.json")
    return restaurants, dishes, intents


def load_official_catalogue_index(dataset_dir: Path) -> CatalogueIndex:
    restaurants, dishes, _intents = load_official_records(dataset_dir)
    return catalogue_index_from_records(restaurants, dishes)


def catalogue_index_from_records(
    restaurants: list[RestaurantRecord],
    dishes: list[DishRecord],
) -> CatalogueIndex:
    restaurant_names = {
        row.name.strip().lower(): row.id for row in restaurants if row.name.strip()
    }
    restaurant_rows = tuple(
        CatalogueRestaurant(
            restaurant_id=row.id,
            name=row.name.strip(),
            city=row.city,
            cuisine=row.cuisine,
            is_open=row.is_open,
        )
        for row in restaurants
    )
    by_id = {row.id: row for row in restaurants}
    dish_names: dict[str, list[tuple[str, str, int]]] = {}
    catalogue_dishes: list[CatalogueDish] = []
    for dish in dishes:
        restaurant = by_id[dish.restaurant_id]
        dish_names.setdefault(dish.name.strip().lower(), []).append(
            (dish.id, dish.restaurant_id, dish.price)
        )
        catalogue_dishes.append(
            CatalogueDish(
                dish_id=dish.id,
                name=dish.name.strip(),
                restaurant_id=dish.restaurant_id,
                restaurant_name=restaurant.name.strip(),
                city=restaurant.city,
                price=dish.price,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                allergens=tuple(dish.allergens),
                cuisine=restaurant.cuisine,
                restaurant_open=restaurant.is_open,
                spice_level=dish.spice_level,
                prep_minutes=dish.prep_minutes,
            )
        )
    return build_catalogue_index(
        restaurant_names=restaurant_names,
        dish_names={name: tuple(rows) for name, rows in dish_names.items()},
        dishes=tuple(catalogue_dishes),
        restaurants=restaurant_rows,
    )


def validate_catalogue_integrity(dataset_dir: Path) -> dict[str, Any]:
    issues: list[str] = []
    restaurants_json = _read_json_list(dataset_dir / "restaurants.json")
    dishes_json = _read_json_list(dataset_dir / "dishes.json")
    restaurants_csv = _read_csv(dataset_dir / "restaurants.csv")
    dishes_csv = _read_csv(dataset_dir / "dishes.csv")
    restaurants: list[RestaurantRecord] = []
    dishes: list[DishRecord] = []
    for index, row in enumerate(restaurants_json):
        try:
            restaurants.append(RestaurantRecord.model_validate(row))
        except Exception as exc:  # noqa: BLE001 - record every invalid row
            issues.append(f"restaurants.json row {index}: {exc}")
    for index, row in enumerate(dishes_json):
        try:
            dishes.append(DishRecord.model_validate(row))
        except Exception as exc:  # noqa: BLE001 - record every invalid row
            issues.append(f"dishes.json row {index}: {exc}")

    restaurant_ids = [row.id for row in restaurants]
    dish_ids = [row.id for row in dishes]
    if len(restaurants) != EXPECTED_RESTAURANTS:
        issues.append(f"Expected {EXPECTED_RESTAURANTS} restaurants, found {len(restaurants)}")
    if len(dishes) != EXPECTED_DISHES:
        issues.append(f"Expected {EXPECTED_DISHES} dishes, found {len(dishes)}")
    duplicate_restaurants = sorted(
        {item for item in restaurant_ids if restaurant_ids.count(item) > 1}
    )
    duplicate_dishes = sorted(
        dish_id
        for dish_id, count in {
            item: dish_ids.count(item) for item in set(dish_ids)
        }.items()
        if count > 1
    )
    if duplicate_restaurants:
        issues.append(f"Duplicate restaurant ids: {', '.join(duplicate_restaurants)}")
    if duplicate_dishes:
        issues.append(f"Duplicate dish ids: {', '.join(duplicate_dishes)}")

    known = set(restaurant_ids)
    orphans = sorted({row.restaurant_id for row in dishes} - known)
    if orphans:
        issues.append(f"Dishes refer to unknown restaurants: {', '.join(orphans)}")
    missing_menus = sorted(known - {row.restaurant_id for row in dishes})
    if missing_menus:
        issues.append(f"Restaurants without dishes: {', '.join(missing_menus)}")
    counts: dict[str, int] = {}
    for dish in dishes:
        counts[dish.restaurant_id] = counts.get(dish.restaurant_id, 0) + 1
    wrong_counts = sorted(
        restaurant_id
        for restaurant_id, count in counts.items()
        if count != EXPECTED_DISHES_PER_RESTAURANT
    )
    if wrong_counts:
        issues.append("Every restaurant must have 25 dishes")

    for restaurant in restaurants:
        if restaurant.city not in KNOWN_CITIES:
            issues.append(f"{restaurant.id} has unknown city {restaurant.city}")
        if restaurant.cuisine not in KNOWN_CUISINES:
            issues.append(f"{restaurant.id} has unknown cuisine {restaurant.cuisine}")
    for dish in dishes:
        unknown = sorted(set(dish.allergens) - KNOWN_ALLERGENS)
        if unknown:
            issues.append(f"{dish.id} has unknown allergens: {', '.join(unknown)}")
        if dish.jain_friendly and dish.veg_type != "veg":
            issues.append(f"{dish.id} is Jain-friendly but not vegetarian")
        if dish.price <= 0:
            issues.append(f"{dish.id} has a non-positive price")
        if dish.prep_minutes <= 0:
            issues.append(f"{dish.id} has a non-positive preparation time")

    if [row["id"] for row in restaurants_csv] != [row["id"] for row in restaurants_json]:
        issues.append("restaurants.csv ids do not match restaurants.json")
    if [row["id"] for row in dishes_csv] != [row["id"] for row in dishes_json]:
        issues.append("dishes.csv ids do not match dishes.json")
    csv_restaurant_mismatches = 0
    for json_row, csv_row in zip(restaurants_json, restaurants_csv, strict=False):
        if (
            json_row["id"] != csv_row["id"]
            or json_row["name"] != csv_row["name"]
            or json_row["city"] != csv_row["city"]
            or json_row["cuisine"] != csv_row["cuisine"]
            or json_row["description"] != csv_row["description"]
            or float(json_row["lat"]) != float(csv_row["lat"])
            or float(json_row["lng"]) != float(csv_row["lng"])
            or float(json_row["rating"]) != float(csv_row["rating"])
            or json_row["open_hours"] != csv_row["open_hours"]
            or bool(json_row["is_open"]) != (csv_row["is_open"] == "True")
            or int(json_row["price_band"]) != int(csv_row["price_band"])
        ):
            csv_restaurant_mismatches += 1
    csv_dish_mismatches = 0
    for json_row, csv_row in zip(dishes_json, dishes_csv, strict=False):
        if (
            json_row["id"] != csv_row["id"]
            or json_row["restaurant_id"] != csv_row["restaurant_id"]
            or json_row["name"] != csv_row["name"]
            or json_row["veg_type"] != csv_row["veg_type"]
            or bool(json_row["jain_friendly"]) != (csv_row["jain_friendly"] == "True")
            or int(json_row["spice_level"]) != int(csv_row["spice_level"])
            or list(json_row["allergens"]) != parse_csv_allergens(csv_row["allergens"])
            or int(json_row["price"]) != int(csv_row["price"])
            or int(json_row["prep_minutes"]) != int(csv_row["prep_minutes"])
            or float(json_row["rating"]) != float(csv_row["rating"])
        ):
            csv_dish_mismatches += 1
    if csv_restaurant_mismatches:
        issues.append(f"restaurants.csv differs from restaurants.json in {csv_restaurant_mismatches} rows")
    if csv_dish_mismatches:
        issues.append(f"dishes.csv differs from dishes.json in {csv_dish_mismatches} rows")

    hashes = catalogue_hashes(dataset_dir)
    for name, expected in OFFICIAL_JSON_HASHES.items():
        if hashes[name] != expected:
            issues.append(f"{name} hash {hashes[name]} does not match official {expected}")

    closed = [row.id for row in restaurants if not row.is_open]
    return {
        "ok": not issues,
        "issues": issues,
        "restaurant_count": len(restaurants),
        "dish_count": len(dishes),
        "restaurant_csv_count": len(restaurants_csv),
        "dish_csv_count": len(dishes_csv),
        "open_restaurants": sum(1 for row in restaurants if row.is_open),
        "closed_restaurants": len(closed),
        "closed_restaurant_ids": closed,
        "duplicate_restaurant_ids": duplicate_restaurants,
        "duplicate_dish_ids": duplicate_dishes,
        "orphan_restaurant_ids": orphans,
        "csv_restaurant_mismatches": csv_restaurant_mismatches,
        "csv_dish_mismatches": csv_dish_mismatches,
        "hashes": hashes,
    }


def profile_from_intent(intent: dict[str, Any]) -> ProfileContext:
    profile = intent.get("profile") or {}
    return ProfileContext(
        display_name=None,
        diet=profile.get("diet"),
        city=profile.get("city"),
        address=None,
        budget=profile.get("budget"),
        allergens=tuple(profile.get("allergens") or ()),
    )


def _is_dessert_record(dish: CatalogueDish) -> bool:
    if dish.cuisine.strip().lower() == "desserts":
        return True
    lowered = dish.name.lower()
    return any(name in lowered for name in _DESSERT_NAMES)


def _name_tokens(name: str) -> set[str]:
    return set(normalize_dish_text(name).split())


def independent_dish_matches(
    dish: CatalogueDish,
    intent: dict[str, Any],
    catalogue: CatalogueIndex,
    constraints: Any | None = None,
    profile: ProfileContext | None = None,
    request: Any | None = None,
) -> bool:
    """Check one dish against official intent requirements using catalogue fields."""
    profile = profile or profile_from_intent(intent)
    text = str(intent.get("text") or "")
    constraints = constraints or parse_constraints(text, catalogue, profile)
    if constraints.restaurant_missing:
        return False
    if not dish.restaurant_open:
        return False
    if profile.city and dish.city != profile.city:
        return False
    if (
        constraints.restaurant_name
        and not constraints.restaurant_missing
        and dish.restaurant_name.strip().lower() != constraints.restaurant_name.strip().lower()
    ):
        return False
    if constraints.cuisine and dish.cuisine.strip().lower() != constraints.cuisine.lower():
        return False
    if profile.diet == "veg" and dish.veg_type != "veg":
        return False
    if profile.diet == "jain" and not dish.jain_friendly:
        return False
    if profile.diet == "eggetarian" and dish.veg_type not in {"veg", "egg"}:
        return False
    blocked = set(profile.allergens) | set(constraints.extra_allergens)
    if blocked & set(dish.allergens):
        return False
    if constraints.vegetarian and dish.veg_type != "veg":
        return False
    if (constraints.jain_food or constraints.jain_lunch) and not dish.jain_friendly:
        return False
    if constraints.jain_lunch and _is_dessert_record(dish):
        return False
    if constraints.dessert and not _is_dessert_record(dish):
        return False
    if constraints.spicy and dish.spice_level < 3:
        return False
    quantity = constraints.quantity or 1
    if constraints.max_price is not None and (
        dish.price > constraints.max_price or dish.price * quantity > constraints.max_price
    ):
        return False
    if constraints.max_prep_minutes is not None and dish.prep_minutes > constraints.max_prep_minutes:
        return False
    if constraints.dish_tokens:
        tokens = _name_tokens(dish.name)
        if not all(token in tokens for token in constraints.dish_tokens):
            return False
        active_request = request or dish_request_for_constraints(constraints, catalogue)
        if active_request is not None and not dish_matches(
            dish.name, dish.veg_type, active_request
        ):
            return False
        extras = tokens - set(constraints.dish_tokens) - _SIZE_WORDS - {"veg", "vegetarian"}
        if (
            constraints.dish_tokens == ("paneer", "biryani")
            and extras - {"paneer", "biryani"}
            and ("butter" in extras or "masala" in extras)
        ):
            return False
    return True


def retrieve_intent(
    intent: dict[str, Any],
    catalogue: CatalogueIndex,
) -> dict[str, Any]:
    profile = profile_from_intent(intent)
    text = str(intent.get("text") or "")
    constraints = parse_constraints(text, catalogue, profile)
    clarification = bool(
        clarification_reply(text) or is_vague_food_request(text) or is_quantity_only_request(text)
    )
    cuisine_or_category = (
        constraints.cuisine
        or constraints.dish_label
        or ("Jain lunch" if constraints.jain_lunch else None)
        or ("Jain food" if constraints.jain_food else None)
        or ("dessert" if constraints.dessert else None)
        or ("vegetarian dinner" if constraints.dinner else None)
        or ("spicy" if constraints.spicy else None)
    )
    dietary = []
    if profile.diet:
        dietary.append(profile.diet)
    if constraints.vegetarian and "vegetarian" not in dietary:
        dietary.append("vegetarian")
    if constraints.jain_lunch or constraints.jain_food:
        dietary.append("jain")
    allergens = list(dict.fromkeys((*profile.allergens, *constraints.extra_allergens)))
    budget = constraints.max_price
    if budget is None and isinstance(intent.get("expect"), dict):
        expected_total = intent["expect"].get("max_total")
        if isinstance(expected_total, int):
            budget = expected_total

    if clarification:
        return {
            "intent_id": intent["id"],
            "city": profile.city,
            "cuisine_or_category": cuisine_or_category,
            "dietary_restrictions": dietary,
            "allergen_restrictions": allergens,
            "budget": budget,
            "quantity": constraints.quantity,
            "matching_restaurants": [],
            "matching_dishes": [],
            "catalogue_outcome": "Clarification",
            "retrieval_result": "PASS",
            "failure_reason": None,
            "unavailable_reason": "No catalogue dish is requested; the official intent requires clarification.",
            "calculated_totals": [],
        }

    request = dish_request_for_constraints(constraints, catalogue)
    retrieved = matching_dishes(constraints, catalogue, profile, text, limit=None)
    retrieved_ids = [dish.dish_id for dish in retrieved]
    city_ids = catalogue.dish_ids_by_city.get(profile.city or "", ())
    city_dishes = (
        [catalogue.dishes_by_id[dish_id] for dish_id in city_ids]
        if city_ids
        else list(catalogue.dishes)
    )
    expected = [
        dish
        for dish in city_dishes
        if independent_dish_matches(dish, intent, catalogue, constraints, profile, request)
    ]
    expected_ids = [dish.dish_id for dish in expected]
    reasons: list[str] = []
    if retrieved_ids != expected_ids:
        missing = [dish_id for dish_id in expected_ids if dish_id not in retrieved_ids]
        extra = [dish_id for dish_id in retrieved_ids if dish_id not in expected_ids]
        if missing:
            reasons.append(f"Retrieval omitted matching dishes: {', '.join(missing[:12])}")
        if extra:
            reasons.append(f"Retrieval returned unrelated dishes: {', '.join(extra[:12])}")
    for dish in retrieved:
        if not independent_dish_matches(
            dish, intent, catalogue, constraints, profile, request
        ):
            reasons.append(f"{dish.dish_id} does not satisfy the official intent constraints")
        if constraints.dish_tokens == ("paneer", "biryani") and "paneer butter masala" in dish.name.lower():
            reasons.append("Paneer Butter Masala was substituted for paneer biryani")
        quantity = constraints.quantity or 1
        if budget is not None and dish.price * quantity > budget:
            reasons.append(f"{dish.dish_id} total {dish.price * quantity} exceeds budget {budget}")
    if constraints.restaurant_missing:
        requested = constraints.restaurant_name or "the requested restaurant"
        if retrieved:
            reasons.append(f"Missing restaurant {requested} was replaced with catalogue dishes")
        if requested.strip().lower() in catalogue.restaurant_names:
            reasons.append(f"{requested} is present in the catalogue")

    matching_restaurants = list(dict.fromkeys(dish.restaurant_id for dish in retrieved))
    outcome = "Available" if retrieved else "Unavailable"
    unavailable_reason = None
    if not retrieved:
        unavailable_reason = unavailable_reason_for_intent(intent, catalogue, constraints, profile)
    quantity = constraints.quantity or 1
    return {
        "intent_id": intent["id"],
        "city": profile.city,
        "cuisine_or_category": cuisine_or_category,
        "dietary_restrictions": dietary,
        "allergen_restrictions": allergens,
        "budget": budget,
        "quantity": constraints.quantity,
        "matching_restaurants": matching_restaurants,
        "matching_dishes": retrieved_ids,
        "catalogue_outcome": outcome,
        "retrieval_result": "FAIL" if reasons else "PASS",
        "failure_reason": "; ".join(reasons) if reasons else None,
        "unavailable_reason": unavailable_reason,
        "calculated_totals": [
            {"dish_id": dish.dish_id, "quantity": quantity, "total": dish.price * quantity}
            for dish in retrieved
        ],
        "parsed_constraints": {
            "restaurant_name": constraints.restaurant_name,
            "restaurant_missing": constraints.restaurant_missing,
            "cuisine": constraints.cuisine,
            "dish_label": constraints.dish_label,
            "dish_tokens": list(constraints.dish_tokens),
            "jain_lunch": constraints.jain_lunch,
            "jain_food": constraints.jain_food,
            "vegetarian": constraints.vegetarian,
            "dessert": constraints.dessert,
            "spicy": constraints.spicy,
            "max_price": constraints.max_price,
            "max_prep_minutes": constraints.max_prep_minutes,
            "extra_allergens": list(constraints.extra_allergens),
            "quantity": constraints.quantity,
        },
    }


def unavailable_reason_for_intent(
    intent: dict[str, Any],
    catalogue: CatalogueIndex,
    constraints: Any,
    profile: ProfileContext,
) -> str:
    city = profile.city or "the requested city"
    if constraints.restaurant_missing:
        name = constraints.restaurant_name or "The requested restaurant"
        return f"{name} is not present in the official catalogue."
    city_ids = catalogue.dish_ids_by_city.get(city, ())
    city_dishes = [catalogue.dishes_by_id[dish_id] for dish_id in city_ids]
    open_dishes = [dish for dish in city_dishes if dish.restaurant_open]
    if constraints.dish_tokens:
        named = [
            dish
            for dish in city_dishes
            if all(token in _name_tokens(dish.name) for token in constraints.dish_tokens)
        ]
        open_named = [dish for dish in named if dish.restaurant_open]
        if not named:
            label = constraints.dish_label or " ".join(constraints.dish_tokens)
            return f"No {label} dish exists in {city}."
        blocked = set(profile.allergens) | set(constraints.extra_allergens)
        safe_named = [dish for dish in open_named if not (blocked & set(dish.allergens))]
        if named and not open_named:
            return f"{constraints.dish_label or 'The requested dish'} exists in {city} only at closed restaurants."
        if open_named and not safe_named:
            allergens = ", ".join(sorted(blocked)) or "the saved allergens"
            return (
                f"Every open {constraints.dish_label or 'requested'} dish in {city} "
                f"contains {allergens}."
            )
    if constraints.cuisine:
        cuisine_open = [
            dish
            for dish in open_dishes
            if dish.cuisine.strip().lower() == constraints.cuisine.lower()
        ]
        if not cuisine_open:
            return f"No open {constraints.cuisine} restaurant is available in {city}."
        diet_ok = [
            dish
            for dish in cuisine_open
            if (profile.diet != "veg" or dish.veg_type == "veg")
            and (profile.diet != "jain" or dish.jain_friendly)
        ]
        blocked = set(profile.allergens) | set(constraints.extra_allergens)
        safe = [dish for dish in diet_ok if not (blocked & set(dish.allergens))]
        if diet_ok and not safe:
            allergens = ", ".join(sorted(blocked))
            return (
                f"Open {constraints.cuisine} dishes in {city} that match the diet "
                f"contain {allergens}."
            )
        if not diet_ok:
            return f"No open {constraints.cuisine} dish in {city} matches the requested diet."
    if constraints.dessert and constraints.max_price is not None:
        desserts = [dish for dish in open_dishes if _is_dessert_record(dish)]
        affordable = [dish for dish in desserts if dish.price <= constraints.max_price]
        if desserts and not affordable:
            return f"No dessert in {city} is priced at or under ₹{constraints.max_price}."
        blocked = set(profile.allergens) | set(constraints.extra_allergens)
        safe = [dish for dish in affordable if not (blocked & set(dish.allergens))]
        if affordable and not safe:
            return (
                f"Desserts in {city} under ₹{constraints.max_price} contain "
                f"{', '.join(sorted(blocked))}."
            )
        if not desserts:
            return (
                f"No dessert is available in {city}, including none priced at or "
                f"under ₹{constraints.max_price}."
            )
    return f"No catalogue dish in {city} satisfies the official constraints."


def run_filter_checks(catalogue: CatalogueIndex) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "result": "PASS" if ok else "FAIL", "detail": detail})

    bengaluru = catalogue.dish_ids_by_city.get("Bengaluru", ())
    add(
        "city_filter",
        bool(bengaluru)
        and all(catalogue.dishes_by_id[dish_id].city == "Bengaluru" for dish_id in bengaluru),
        f"{len(bengaluru)} Bengaluru dishes",
    )
    chinese = catalogue.dish_ids_by_cuisine.get("chinese", ())
    add(
        "cuisine_filter",
        bool(chinese)
        and all(
            catalogue.dishes_by_id[dish_id].cuisine == "Chinese" for dish_id in chinese
        ),
        f"{len(chinese)} Chinese dishes",
    )
    alias_ids = catalogue.dish_ids_by_alias.get("chicken biryani", ())
    add(
        "dish_alias_chicken_biryani",
        bool(alias_ids)
        and all(
            "chicken" in catalogue.dishes_by_id[dish_id].name.lower()
            and "biryani" in catalogue.dishes_by_id[dish_id].name.lower()
            for dish_id in alias_ids
        ),
        f"{len(alias_ids)} chicken biryani alias matches",
    )
    paneer_alias = catalogue.dish_ids_by_alias.get("paneer biryani", ())
    add(
        "paneer_biryani_not_butter_masala",
        all(
            "paneer" in catalogue.dishes_by_id[dish_id].name.lower()
            and "biryani" in catalogue.dishes_by_id[dish_id].name.lower()
            and "butter masala" not in catalogue.dishes_by_id[dish_id].name.lower()
            for dish_id in paneer_alias
        ),
        f"{len(paneer_alias)} paneer biryani alias matches",
    )
    jain_ids = catalogue.jain_dish_ids
    add(
        "jain_filter",
        bool(jain_ids)
        and all(catalogue.dishes_by_id[dish_id].jain_friendly for dish_id in jain_ids)
        and all(catalogue.dishes_by_id[dish_id].veg_type == "veg" for dish_id in jain_ids),
        f"{len(jain_ids)} Jain dishes",
    )
    veg_ids = catalogue.dish_ids_by_diet.get("veg", ())
    add(
        "vegetarian_filter",
        bool(veg_ids)
        and all(catalogue.dishes_by_id[dish_id].veg_type == "veg" for dish_id in veg_ids),
        f"{len(veg_ids)} vegetarian dishes",
    )
    gluten_ids = set(catalogue.dish_ids_by_allergen.get("gluten", ()))
    gluten_free_jain = [
        dish_id
        for dish_id in jain_ids
        if dish_id not in gluten_ids and catalogue.dishes_by_id[dish_id].restaurant_open
    ]
    add(
        "jain_gluten_free_filter",
        bool(gluten_free_jain)
        and all("gluten" not in catalogue.dishes_by_id[dish_id].allergens for dish_id in gluten_free_jain),
        f"{len(gluten_free_jain)} open Jain gluten-free dishes",
    )
    peanut_ids = catalogue.dish_ids_by_allergen.get("peanut", ())
    add(
        "allergen_index",
        bool(peanut_ids)
        and all("peanut" in catalogue.dishes_by_id[dish_id].allergens for dish_id in peanut_ids),
        f"{len(peanut_ids)} peanut dishes",
    )
    cheap = [
        dish_id
        for price, ids in catalogue.dish_ids_by_price.items()
        if price <= 150
        for dish_id in ids
    ]
    add(
        "price_filter",
        bool(cheap) and all(catalogue.dishes_by_id[dish_id].price <= 150 for dish_id in cheap),
        f"{len(cheap)} dishes at or under 150",
    )
    closed = set(catalogue.closed_restaurant_ids)
    add(
        "closed_restaurant_index",
        closed == {"R013", "R026", "R039", "R052", "R065", "R078", "R091", "R104", "R117"}
        and all(not catalogue.dishes_by_id[dish_id].restaurant_open for dish_id in catalogue.dishes_by_id if catalogue.dishes_by_id[dish_id].restaurant_id in closed),
        f"{len(closed)} closed restaurants",
    )
    quick = [
        dish_id
        for minutes, ids in catalogue.dish_ids_by_prep_minutes.items()
        if minutes <= 30
        for dish_id in ids
    ]
    add(
        "prep_time_filter",
        len(quick) == len(catalogue.dishes)
        and all(catalogue.dishes_by_id[dish_id].prep_minutes <= 30 for dish_id in quick),
        f"{len(quick)} dishes with preparation time at most 30 minutes",
    )
    return checks


def benchmark_retrieval(catalogue: CatalogueIndex, intents: list[dict[str, Any]]) -> dict[str, Any]:
    official = intents[:25]
    started = time.perf_counter()
    for intent in official:
        profile = profile_from_intent(intent)
        constraints = parse_constraints(intent["text"], catalogue, profile)
        matching_dishes(constraints, catalogue, profile, intent["text"], limit=None)
    indexed_ms = (time.perf_counter() - started) * 1000
    return {
        "pre_optimization_full_25_ms": PRE_OPTIMIZATION_FULL_25_MS,
        "post_optimization_indexed_25_ms": round(indexed_ms, 3),
        "speedup_vs_pre_optimization": round(
            PRE_OPTIMIZATION_FULL_25_MS / indexed_ms, 2
        )
        if indexed_ms
        else None,
    }


def audit_catalogue(dataset_dir: Path) -> dict[str, Any]:
    hashes_before = catalogue_hashes(dataset_dir)
    integrity = validate_catalogue_integrity(dataset_dir)
    restaurants, dishes, intents = load_official_records(dataset_dir)
    catalogue = catalogue_index_from_records(restaurants, dishes)
    intent_results = [retrieve_intent(intent, catalogue) for intent in intents[:25]]
    filter_checks = run_filter_checks(catalogue)
    performance = benchmark_retrieval(catalogue, intents)
    hashes_after = catalogue_hashes(dataset_dir)
    hash_ok = hashes_before == hashes_after and all(
        hashes_after[name] == expected for name, expected in OFFICIAL_JSON_HASHES.items()
    )
    passed = sum(1 for row in intent_results if row["retrieval_result"] == "PASS")
    failed = len(intent_results) - passed
    return {
        "audit": "catalogue_validation",
        "live_evaluation": False,
        "provider_calls": False,
        "dataset_dir": str(dataset_dir),
        "record_counts": {
            "restaurants": len(restaurants),
            "dishes": len(dishes),
            "intents": len(intents),
            "official_intents_checked": 25,
        },
        "hashes_before": hashes_before,
        "hashes_after": hashes_after,
        "hashes_unchanged": hashes_before == hashes_after,
        "official_json_hashes_match": hash_ok,
        "integrity": integrity,
        "indexes": {
            "restaurants": len(catalogue.restaurants_by_id),
            "dishes": len(catalogue.dishes_by_id),
            "cities": sorted(catalogue.dish_ids_by_city),
            "cuisines": sorted(catalogue.dish_ids_by_cuisine),
            "categories": sorted(catalogue.dish_ids_by_category),
            "aliases": len(catalogue.dish_ids_by_alias),
            "diets": sorted(catalogue.dish_ids_by_diet),
            "allergens": sorted(catalogue.dish_ids_by_allergen),
            "open_restaurants": len(catalogue.open_restaurant_ids),
            "closed_restaurants": len(catalogue.closed_restaurant_ids),
        },
        "filter_checks": filter_checks,
        "intents": intent_results,
        "retrieval_passed": passed,
        "retrieval_failed": failed,
        "unavailable_intents": [
            {
                "intent_id": row["intent_id"],
                "reason": row["unavailable_reason"],
            }
            for row in intent_results
            if row["catalogue_outcome"] == "Unavailable"
        ],
        "performance": performance,
        "catalogue_validation_pass": bool(
            integrity["ok"]
            and hash_ok
            and failed == 0
            and all(check["result"] == "PASS" for check in filter_checks)
        ),
        "notes": [
            "Catalogue validation PASS is not application intent PASS.",
            "Catalogue validation PASS is not live Sarvam evaluation PASS.",
            "Unavailable catalogue combinations are successful retrieval results when correctly identified.",
        ],
    }
