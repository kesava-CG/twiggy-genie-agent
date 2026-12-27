"""Keep restaurant, dish and price claims tied to Commerce tool results."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.types import ASGIApp

from backend.app.deps import get_db
from backend.app.genie.dish_aliases import CATALOGUE_ALIASES, REQUEST_ALIASES
from backend.app.genie.dish_match import (
    DishRequest,
    classify_dish_match,
    dish_allowed,
    dish_matches,
    dish_request,
    distinctive_tokens,
    match_rank,
    normalize_dish_text,
    requested_city,
    same_category,
)
from backend.app.genie.language import reply_style
from backend.app.genie.personalization import ProfileContext
from backend.app.genie.request_constraints import (
    constraint_reply,
    dish_satisfies_constraints,
    parse_constraints,
)
from backend.app.models import Dish, Restaurant

_AMOUNT = re.compile(r"(?:₹|\$)\s*(\d+)")
_CATALOGUE_ID = re.compile(r"\b([DR]\d{3,4})\b")
_CLAIM = re.compile(
    r"\b(?:available|availability|serves|serving|menu|price|costs?|has|have|at)\b",
    re.IGNORECASE,
)
_PRICE_KEYS = frozenset({"price", "unit_price", "line_total", "total"})
_ID_KEYS = frozenset({"id", "dish_id", "restaurant_id"})
_NAME_TOKEN = re.compile(r"[a-z0-9]+")
_SIZE_SUFFIX = re.compile(r"\s*\((?:combo|large|regular|special)\)\s*$", re.IGNORECASE)
_DESSERT_NAMES = (
    "gulab jamun",
    "chocolate brownie",
    "fruit custard",
    "peanut chikki",
    "rasmalai",
)
_CATALOGUE_CACHE_ATTR = "genie_catalogue_index"
UNGROUNDED_REPLY = (
    "I can only quote restaurants, dishes and prices from the current catalogue results. "
    "Please ask me to search again."
)
UNAVAILABLE_REPLY = (
    "That dish is not available in the current catalogue results. "
    "I can suggest alternatives from the restaurants and menus I just retrieved."
)
UNAVAILABLE_REPLY_TE = (
    "ఆ వంటకం ప్రస్తుత కేటలాగ్ ఫలితాల్లో అందుబాటులో లేదు. "
    "ఇప్పుడు తెచ్చిన రెస్టారెంట్లు మరియు మెనూల నుంచి ప్రత్యామ్నాయాలు చెప్పగలను."
)
UNGROUNDED_REPLY_TE = (
    "ప్రస్తుత కేటలాగ్ ఫలితాల నుంచి మాత్రమే రెస్టారెంట్లు, వంటకాలు మరియు ధరలు చెప్పగలను. "
    "దయచేసి మళ్లీ వెతకమని అడగండి."
)


@dataclass(frozen=True)
class CatalogueDish:
    """One official catalogue dish used for relevance matching."""

    dish_id: str
    name: str
    restaurant_id: str
    restaurant_name: str
    city: str
    price: int
    veg_type: str
    jain_friendly: bool
    allergens: tuple[str, ...]
    cuisine: str = ""
    restaurant_open: bool = True
    spice_level: int = 0
    prep_minutes: int = 0


@dataclass(frozen=True)
class CatalogueRestaurant:
    """One official restaurant used for catalogue lookup."""

    restaurant_id: str
    name: str
    city: str
    cuisine: str
    is_open: bool


@dataclass(frozen=True)
class CatalogueIndex:
    """Official restaurant and dish names used to detect invented claims."""

    restaurant_names: dict[str, str]
    dish_names: dict[str, tuple[tuple[str, str, int], ...]]
    dishes: tuple[CatalogueDish, ...] = ()
    restaurants_by_id: dict[str, CatalogueRestaurant] = field(default_factory=dict)
    dishes_by_id: dict[str, CatalogueDish] = field(default_factory=dict)
    dish_ids_by_city: dict[str, tuple[str, ...]] = field(default_factory=dict)
    dish_ids_by_restaurant: dict[str, tuple[str, ...]] = field(default_factory=dict)
    dish_ids_by_cuisine: dict[str, tuple[str, ...]] = field(default_factory=dict)
    dish_ids_by_category: dict[str, tuple[str, ...]] = field(default_factory=dict)
    dish_ids_by_normalized_name: dict[str, tuple[str, ...]] = field(default_factory=dict)
    dish_ids_by_alias: dict[str, tuple[str, ...]] = field(default_factory=dict)
    dish_ids_by_diet: dict[str, tuple[str, ...]] = field(default_factory=dict)
    jain_dish_ids: tuple[str, ...] = ()
    dish_ids_by_allergen: dict[str, tuple[str, ...]] = field(default_factory=dict)
    open_restaurant_ids: tuple[str, ...] = ()
    closed_restaurant_ids: tuple[str, ...] = ()
    open_dish_ids: tuple[str, ...] = ()
    dish_ids_by_price: dict[int, tuple[str, ...]] = field(default_factory=dict)
    dish_ids_by_prep_minutes: dict[int, tuple[str, ...]] = field(default_factory=dict)
    dish_name_list: tuple[str, ...] = ()
    name_tokens_by_id: dict[str, frozenset[str]] = field(default_factory=dict)
    normalized_name_by_id: dict[str, str] = field(default_factory=dict)


def _base_dish_name(name: str) -> str:
    return _SIZE_SUFFIX.sub("", name).strip()


def _dish_category(dish: CatalogueDish) -> str:
    lowered = dish.name.lower()
    if dish.cuisine.strip().lower() == "desserts" or any(name in lowered for name in _DESSERT_NAMES):
        return "dessert"
    cuisine = dish.cuisine.strip().lower()
    return cuisine or "uncategorized"


def _alias_keys_for_dish(dish: CatalogueDish) -> tuple[str, ...]:
    base = _base_dish_name(dish.name)
    keys = {normalize_dish_text(dish.name), normalize_dish_text(base)}
    for alias in CATALOGUE_ALIASES.get(base, ()):
        keys.add(normalize_dish_text(alias))
    for label, aliases in REQUEST_ALIASES.items():
        if label in normalize_dish_text(dish.name):
            keys.add(normalize_dish_text(label))
            keys.update(normalize_dish_text(alias) for alias in aliases)
    return tuple(key for key in keys if key)


def build_catalogue_index(
    restaurant_names: dict[str, str],
    dish_names: dict[str, tuple[tuple[str, str, int], ...]],
    dishes: tuple[CatalogueDish, ...] | list[CatalogueDish],
    restaurants: tuple[CatalogueRestaurant, ...] | list[CatalogueRestaurant] = (),
) -> CatalogueIndex:
    """Build reusable in-memory lookup maps from one catalogue snapshot."""
    dish_rows = tuple(dishes)
    restaurant_rows = tuple(restaurants)
    if not restaurant_rows:
        seen: dict[str, CatalogueRestaurant] = {}
        for dish in dish_rows:
            if dish.restaurant_id in seen:
                continue
            seen[dish.restaurant_id] = CatalogueRestaurant(
                restaurant_id=dish.restaurant_id,
                name=dish.restaurant_name,
                city=dish.city,
                cuisine=dish.cuisine,
                is_open=dish.restaurant_open,
            )
        restaurant_rows = tuple(seen.values())

    dishes_by_id = {dish.dish_id: dish for dish in dish_rows}
    restaurants_by_id = {row.restaurant_id: row for row in restaurant_rows}
    by_city: dict[str, list[str]] = defaultdict(list)
    by_restaurant: dict[str, list[str]] = defaultdict(list)
    by_cuisine: dict[str, list[str]] = defaultdict(list)
    by_category: dict[str, list[str]] = defaultdict(list)
    by_name: dict[str, list[str]] = defaultdict(list)
    by_alias: dict[str, list[str]] = defaultdict(list)
    by_diet: dict[str, list[str]] = defaultdict(list)
    by_allergen: dict[str, list[str]] = defaultdict(list)
    by_price: dict[int, list[str]] = defaultdict(list)
    by_prep: dict[int, list[str]] = defaultdict(list)
    jain_ids: list[str] = []
    open_dish_ids: list[str] = []
    name_tokens_by_id: dict[str, frozenset[str]] = {}
    normalized_name_by_id: dict[str, str] = {}
    dish_name_list: list[str] = []

    for dish in dish_rows:
        dish_name_list.append(dish.name)
        normalized = normalize_dish_text(dish.name)
        tokens = frozenset(_NAME_TOKEN.findall(normalized))
        normalized_name_by_id[dish.dish_id] = normalized
        name_tokens_by_id[dish.dish_id] = tokens
        by_city[dish.city].append(dish.dish_id)
        by_restaurant[dish.restaurant_id].append(dish.dish_id)
        by_cuisine[dish.cuisine.strip().lower()].append(dish.dish_id)
        by_category[_dish_category(dish)].append(dish.dish_id)
        by_name[normalized].append(dish.dish_id)
        by_diet[dish.veg_type].append(dish.dish_id)
        by_price[dish.price].append(dish.dish_id)
        by_prep[dish.prep_minutes].append(dish.dish_id)
        if dish.jain_friendly:
            jain_ids.append(dish.dish_id)
        if dish.restaurant_open:
            open_dish_ids.append(dish.dish_id)
        for allergen in dish.allergens:
            by_allergen[allergen].append(dish.dish_id)
        for alias in _alias_keys_for_dish(dish):
            by_alias[alias].append(dish.dish_id)

    dish_names_tuple = tuple(dish_name_list)
    chicken_request = dish_request("chicken biryani", dish_names_tuple)
    if chicken_request is not None:
        for dish in dish_rows:
            if dish_matches(dish.name, dish.veg_type, chicken_request):
                by_alias["chicken biryani"].append(dish.dish_id)
                for alias in REQUEST_ALIASES.get("chicken biryani", ()):
                    by_alias[normalize_dish_text(alias)].append(dish.dish_id)

    open_restaurants = tuple(row.restaurant_id for row in restaurant_rows if row.is_open)
    closed_restaurants = tuple(row.restaurant_id for row in restaurant_rows if not row.is_open)
    return CatalogueIndex(
        restaurant_names=restaurant_names,
        dish_names=dish_names,
        dishes=dish_rows,
        restaurants_by_id=restaurants_by_id,
        dishes_by_id=dishes_by_id,
        dish_ids_by_city={key: tuple(value) for key, value in by_city.items()},
        dish_ids_by_restaurant={key: tuple(value) for key, value in by_restaurant.items()},
        dish_ids_by_cuisine={key: tuple(value) for key, value in by_cuisine.items()},
        dish_ids_by_category={key: tuple(value) for key, value in by_category.items()},
        dish_ids_by_normalized_name={key: tuple(value) for key, value in by_name.items()},
        dish_ids_by_alias={key: tuple(dict.fromkeys(value)) for key, value in by_alias.items()},
        dish_ids_by_diet={key: tuple(value) for key, value in by_diet.items()},
        jain_dish_ids=tuple(jain_ids),
        dish_ids_by_allergen={key: tuple(value) for key, value in by_allergen.items()},
        open_restaurant_ids=open_restaurants,
        closed_restaurant_ids=closed_restaurants,
        open_dish_ids=tuple(open_dish_ids),
        dish_ids_by_price={key: tuple(value) for key, value in by_price.items()},
        dish_ids_by_prep_minutes={key: tuple(value) for key, value in by_prep.items()},
        dish_name_list=dish_names_tuple,
        name_tokens_by_id=name_tokens_by_id,
        normalized_name_by_id=normalized_name_by_id,
    )


def catalogue_dishes_for_city(catalogue: CatalogueIndex, city: str | None) -> tuple[CatalogueDish, ...]:
    """Return catalogue dishes for one city, preserving catalogue order."""
    if not city or not catalogue.dish_ids_by_city or not catalogue.dishes_by_id:
        return catalogue.dishes
    return tuple(
        catalogue.dishes_by_id[dish_id]
        for dish_id in catalogue.dish_ids_by_city.get(city, ())
        if dish_id in catalogue.dishes_by_id
    )


@dataclass
class DishFact:
    dish_id: str
    name: str
    restaurant_id: str
    price: int | None = None
    veg_type: str | None = None
    jain_friendly: bool | None = None
    allergens: tuple[str, ...] = ()


@dataclass
class RestaurantFact:
    restaurant_id: str
    name: str
    rating: float | None = None
    is_open: bool | None = None


class TurnFacts:
    """Facts observed from this user turn's tool results."""

    def __init__(self) -> None:
        self.prices: set[int] = set()
        self.names: set[str] = set()
        self.ids: set[str] = set()
        self.dishes: dict[str, DishFact] = {}
        self.restaurants: dict[str, RestaurantFact] = {}
        self.restaurant_ids: set[str] = set()
        self.empty_search = False
        self.empty_menu = False
        self.saw_catalogue = False
        self.truncated = False
        self.menu_lines: list[str] = []

    def absorb(self, payload: object, tool_name: str | None = None) -> None:
        data = payload.get("data") if isinstance(payload, dict) else payload
        if data == {"truncated": True}:
            self.saw_catalogue = True
            self.truncated = True
            return
        if isinstance(data, dict) and (
            str(data.get("id", "")).startswith(("R", "D")) or "restaurant_id" in data
        ):
            self.saw_catalogue = True
        if isinstance(data, list):
            self.saw_catalogue = True
            if tool_name == "search_restaurants" and not data:
                self.empty_search = True
            if tool_name == "get_menu" and not data:
                self.empty_menu = True
            for item in data:
                self._absorb_item(item)
            return
        self._absorb_item(data)

    def absorb_preview(self, preview: object) -> None:
        self._absorb_item(preview)

    def _absorb_item(self, item: object) -> None:
        if isinstance(item, list):
            for child in item:
                self._absorb_item(child)
            return
        if not isinstance(item, dict):
            return
        name = item.get("name")
        if isinstance(name, str) and name.strip():
            self.names.add(name.strip())
        restaurant_name = item.get("restaurant_name")
        if isinstance(restaurant_name, str) and restaurant_name.strip():
            self.names.add(restaurant_name.strip())
        for key in _ID_KEYS:
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                self.ids.add(value.strip())
                if key in {"restaurant_id", "id"} and value.startswith("R"):
                    self.restaurant_ids.add(value.strip())
                    self.saw_catalogue = True
                if value.startswith("D"):
                    self.saw_catalogue = True
        for key in _PRICE_KEYS:
            value = item.get(key)
            if isinstance(value, int):
                self.prices.add(value)
        self._remember_dish(item)
        self._remember_restaurant(item)
        for value in item.values():
            if isinstance(value, dict | list):
                self._absorb_item(value)

    def _remember_dish(self, item: dict) -> None:
        dish_id = item.get("dish_id") or item.get("id")
        restaurant_id = item.get("restaurant_id")
        name = item.get("name")
        if not (
            isinstance(dish_id, str)
            and dish_id.startswith("D")
            and isinstance(restaurant_id, str)
            and restaurant_id.startswith("R")
            and isinstance(name, str)
            and name.strip()
        ):
            return
        price = item.get("price")
        if not isinstance(price, int):
            price = item.get("unit_price") if isinstance(item.get("unit_price"), int) else None
        veg_type = item.get("veg_type")
        jain_friendly = item.get("jain_friendly")
        raw_allergens = item.get("allergens")
        allergens = tuple(
            allergen
            for allergen in (raw_allergens or [])
            if isinstance(allergen, str) and allergen
        )
        fact = DishFact(
            dish_id,
            name.strip(),
            restaurant_id,
            price,
            veg_type.strip() if isinstance(veg_type, str) and veg_type.strip() else None,
            jain_friendly if isinstance(jain_friendly, bool) else None,
            allergens,
        )
        self.dishes[dish_id] = fact
        self.restaurant_ids.add(restaurant_id)
        line = f"{name.strip()} ({dish_id}) at {restaurant_id}"
        if isinstance(price, int):
            line = f"{line} for ₹{price}"
        if line not in self.menu_lines:
            self.menu_lines.append(line)

    def _remember_restaurant(self, item: dict) -> None:
        restaurant_id = item.get("id")
        name = item.get("name")
        if not (
            isinstance(restaurant_id, str)
            and restaurant_id.startswith("R")
            and isinstance(name, str)
            and name.strip()
            and "restaurant_id" not in item
        ):
            return
        rating = item.get("rating")
        if isinstance(rating, bool) or not isinstance(rating, int | float):
            rating = None
        is_open = item.get("is_open")
        if not isinstance(is_open, bool):
            is_open = None
        self.restaurants[restaurant_id] = RestaurantFact(
            restaurant_id,
            name.strip(),
            float(rating) if rating is not None else None,
            is_open,
        )
        self.restaurant_ids.add(restaurant_id)


def load_catalogue_index(app: ASGIApp | None) -> CatalogueIndex | None:
    if app is None:
        return None
    try:
        with _session(app) as session:
            fingerprint = (
                int(session.scalar(select(func.count()).select_from(Restaurant)) or 0),
                int(session.scalar(select(func.count()).select_from(Dish)) or 0),
            )
            cached = getattr(getattr(app, "state", None), _CATALOGUE_CACHE_ATTR, None)
            if (
                isinstance(cached, tuple)
                and len(cached) == 2
                and cached[0] == fingerprint
                and isinstance(cached[1], CatalogueIndex)
            ):
                return cached[1]
            restaurant_rows = list(session.scalars(select(Restaurant)).all())
            restaurants = {
                restaurant.name.strip().lower(): restaurant.id
                for restaurant in restaurant_rows
                if restaurant.name and restaurant.name.strip()
            }
            restaurant_by_id = {restaurant.id: restaurant for restaurant in restaurant_rows}
            catalogue_restaurants = tuple(
                CatalogueRestaurant(
                    restaurant_id=restaurant.id,
                    name=restaurant.name.strip(),
                    city=restaurant.city,
                    cuisine=restaurant.cuisine,
                    is_open=bool(restaurant.is_open),
                )
                for restaurant in restaurant_rows
                if restaurant.name and restaurant.name.strip()
            )
            dishes: dict[str, list[tuple[str, str, int]]] = {}
            catalogue_dishes: list[CatalogueDish] = []
            for dish in session.scalars(select(Dish)).all():
                if not dish.name or not dish.name.strip():
                    continue
                dishes.setdefault(dish.name.strip().lower(), []).append(
                    (dish.id, dish.restaurant_id, dish.price)
                )
                restaurant = restaurant_by_id.get(dish.restaurant_id)
                if restaurant is None:
                    continue
                catalogue_dishes.append(
                    CatalogueDish(
                        dish_id=dish.id,
                        name=dish.name.strip(),
                        restaurant_id=dish.restaurant_id,
                        restaurant_name=restaurant.name.strip(),
                        city=restaurant.city,
                        price=dish.price,
                        veg_type=dish.veg_type,
                        jain_friendly=bool(dish.jain_friendly),
                        allergens=tuple(
                            item for item in (dish.allergens or []) if isinstance(item, str)
                        ),
                        cuisine=restaurant.cuisine,
                        restaurant_open=bool(restaurant.is_open),
                        spice_level=int(dish.spice_level),
                        prep_minutes=int(dish.prep_minutes),
                    )
                )
            index = build_catalogue_index(
                restaurant_names=restaurants,
                dish_names={name: tuple(rows) for name, rows in dishes.items()},
                dishes=tuple(catalogue_dishes),
                restaurants=catalogue_restaurants,
            )
            state = getattr(app, "state", None)
            if state is not None:
                setattr(state, _CATALOGUE_CACHE_ATTR, (fingerprint, index))
            return index
    except (SQLAlchemyError, RuntimeError, StopIteration):
        return None


def grounded_reply(
    reply: str,
    facts: TurnFacts,
    catalogue: CatalogueIndex | None = None,
    language_code: str | None = None,
    user_message: str = "",
    profile: ProfileContext | None = None,
) -> str:
    """Replace a model reply that quotes unsupported catalogue claims."""
    index = catalogue if catalogue is not None else CatalogueIndex({}, {})
    constraints = parse_constraints(user_message, index, profile)
    constrained = constraint_reply(constraints, index, profile, user_message)
    if constrained is not None and (
        constraints.restaurant_missing
        or constraints.cuisine
        or constraints.jain_lunch
        or constraints.jain_food
        or constraints.dinner
        or constraints.dessert
        or constraints.spicy
        or constraints.max_price is not None
        or constraints.max_prep_minutes is not None
    ):
        if isinstance(reply, str) and _constraint_reply_valid(reply, constraints, index, profile):
            return reply
        return constrained
    request = _catalogue_request(user_message, index)
    if request is not None and request.clarify:
        if isinstance(reply, str) and _asks_clarification(reply):
            return reply
        return _clarification_reply(language_code)
    if not isinstance(reply, str) or not reply.strip():
        return _fallback(
            facts,
            language_code=language_code,
            request=request,
            profile=profile,
            catalogue=index,
            user_message=user_message,
        )
    amounts = [int(match) for match in _AMOUNT.findall(reply)]
    if amounts and (not facts.prices or any(amount not in facts.prices for amount in amounts)):
        return _fallback(facts, reply, language_code, request, profile, index, user_message)
    mentioned_ids = set(_CATALOGUE_ID.findall(reply))
    if mentioned_ids and any(item not in facts.ids for item in mentioned_ids):
        return _fallback(facts, reply, language_code, request, profile, index, user_message)
    if facts.truncated and (_CLAIM.search(reply) or _AMOUNT.search(reply) or _CATALOGUE_ID.search(reply)):
        return _fallback(
            facts,
            language_code=language_code,
            request=request,
            profile=profile,
            catalogue=index,
            user_message=user_message,
        )
    if _unsupported_catalogue_claim(reply, facts, index):
        return _fallback(facts, reply, language_code, request, profile, index, user_message)
    if request is not None and _dish_reply_invalid(
        reply,
        facts,
        request,
        profile,
        index,
        user_message,
    ):
        return _fallback(facts, reply, language_code, request, profile, index, user_message)
    if (facts.empty_search or facts.empty_menu) and not facts.names:
        lowered = reply.lower()
        if (
            "unavailable" not in lowered
            and "not available" not in lowered
            and "no restaurant" not in lowered
            and "అందుబాటులో లేదు" not in reply
        ):
            return _unavailable_reply(request, language_code, profile)
    return reply


def _unsupported_catalogue_claim(
    reply: str,
    facts: TurnFacts,
    catalogue: CatalogueIndex,
) -> bool:
    lowered = reply.lower()
    restaurants = [
        (name, restaurant_id)
        for name, restaurant_id in catalogue.restaurant_names.items()
        if name in lowered
    ]
    dishes = [
        (name, rows)
        for name, rows in catalogue.dish_names.items()
        if name in lowered
    ]
    claim = bool(_CLAIM.search(reply) or _AMOUNT.search(reply) or _CATALOGUE_ID.search(reply))
    if not facts.saw_catalogue and not claim and not facts.names:
        return False
    for name, restaurant_id in restaurants:
        if name not in {item.lower() for item in facts.names} and restaurant_id not in facts.ids:
            return True
    if dishes and (facts.saw_catalogue or claim or restaurants):
        fact_names = {item.lower() for item in facts.names}
        for name, _rows in dishes:
            if name not in fact_names:
                return True
    for _restaurant_name, restaurant_id in restaurants:
        for dish_name, _rows in dishes:
            if not _dish_belongs_to_restaurant(facts, dish_name, restaurant_id):
                return True
    if (facts.saw_catalogue or facts.names) and claim:
        fact_names = {item.lower() for item in facts.names}
        if fact_names and not any(name in lowered for name in fact_names):
            return True
        if facts.dishes and _AMOUNT.search(reply):
            dish_names = {dish.name.lower() for dish in facts.dishes.values()}
            dish_ids = set(facts.dishes)
            if not any(name in lowered for name in dish_names) and not any(
                dish_id in reply for dish_id in dish_ids
            ):
                return True
    return False


def _dish_belongs_to_restaurant(facts: TurnFacts, dish_name: str, restaurant_id: str) -> bool:
    matches = [
        dish
        for dish in facts.dishes.values()
        if dish.name.lower() == dish_name and dish.restaurant_id == restaurant_id
    ]
    return bool(matches)


def catalogue_fallback(
    facts: TurnFacts,
    language_code: str | None = None,
    user_message: str = "",
    profile: ProfileContext | None = None,
    catalogue: CatalogueIndex | None = None,
) -> str | None:
    """Build a deterministic reply from this turn's read-only catalogue results."""
    constraints = parse_constraints(user_message, catalogue, profile)
    constrained = constraint_reply(constraints, catalogue, profile, user_message)
    if constrained is not None and (
        constraints.restaurant_missing
        or constraints.cuisine
        or constraints.jain_lunch
        or constraints.jain_food
        or constraints.dinner
        or constraints.dessert
        or constraints.spicy
        or constraints.max_price is not None
        or constraints.max_prep_minutes is not None
    ):
        return constrained
    request = _catalogue_request(user_message, catalogue)
    if request is not None and request.clarify:
        return _clarification_reply(language_code)
    if request is not None:
        if not facts.saw_catalogue and not facts.dishes and not facts.restaurants:
            return None
        return _dish_reply(facts, request, language_code, profile, catalogue, user_message)
    if facts.truncated:
        return None
    lines = _catalogue_lines(facts, profile, catalogue)
    if lines:
        listed = "; ".join(lines)
        if language_code == "te-IN":
            return (
                "ప్రస్తుత కేటలాగ్ ఫలితాలు: "
                f"{listed}. "
                "దయచేసి ఈ అందుబాటులో ఉన్న ఎంపికల్లో ఒకదాన్ని ఎంచుకోండి. "
                "కార్ట్ లేదా ఆర్డర్ మారలేదు."
            )
        return (
            "From the current catalogue results: "
            f"{listed}. "
            "Please choose one of these available options. "
            "Your cart and orders are unchanged. Which dish would you like?"
        )
    if facts.empty_search or facts.empty_menu:
        if language_code == "te-IN":
            return "ప్రస్తుత కేటలాగ్ శోధనలో సరిపోయే ఫలితం రాలేదు. దయచేసి మరో అభ్యర్థన చెప్పండి."
        return UNAVAILABLE_REPLY
    return None


def _catalogue_lines(
    facts: TurnFacts,
    profile: ProfileContext | None = None,
    catalogue: CatalogueIndex | None = None,
) -> list[str]:
    lines: list[str] = []
    dishes = [
        dish
        for dish in facts.dishes.values()
        if _fact_allowed(dish, profile, catalogue)
    ]
    for dish in dishes[:5]:
        restaurant = facts.restaurants.get(dish.restaurant_id)
        place = (
            f"{restaurant.name} ({dish.restaurant_id})"
            if restaurant is not None
            else dish.restaurant_id
        )
        line = f"{dish.name} ({dish.dish_id}) at {place}"
        if dish.veg_type:
            line = f"{line}, {dish.veg_type}"
        if isinstance(dish.price, int):
            line = f"{line}, ₹{dish.price}"
        lines.append(line)
    if lines:
        return lines
    for restaurant in list(facts.restaurants.values())[:5]:
        line = f"{restaurant.name} ({restaurant.restaurant_id})"
        if restaurant.rating is not None:
            line = f"{line}, rating {restaurant.rating:g}"
        if restaurant.is_open is True:
            line = f"{line}, open"
        elif restaurant.is_open is False:
            line = f"{line}, closed"
        lines.append(line)
    return lines


def _fallback(
    facts: TurnFacts,
    reply: str = "",
    language_code: str | None = None,
    request: DishRequest | None = None,
    profile: ProfileContext | None = None,
    catalogue: CatalogueIndex | None = None,
    user_message: str = "",
) -> str:
    if request is not None and request.clarify:
        return _clarification_reply(language_code)
    if request is not None:
        return _dish_reply(facts, request, language_code, profile, catalogue, user_message, reply)
    telugu = language_code == "te-IN"
    allowed_lines = [
        line
        for line in facts.menu_lines
        if any(
            dish.dish_id in line and _fact_allowed(dish, profile, catalogue)
            for dish in facts.dishes.values()
        )
    ]
    if allowed_lines:
        lowered = reply.lower()
        preferred = [
            line
            for line in allowed_lines
            if line.split(" (")[0].lower() in lowered
            or any(dish_id in reply and dish_id in line for dish_id in facts.dishes)
        ]
        chosen = preferred[:5] or allowed_lines[:5]
        listed = "; ".join(chosen)
        if telugu:
            return (
                "ప్రస్తుత కేటలాగ్ ఫలితాలు: "
                f"{listed}. "
                "ఈ ఫలితాల నుంచి మాత్రమే రెస్టారెంట్లు, వంటకాలు మరియు ధరలు చెప్పగలను."
            )
        return (
            "From the current catalogue results: "
            f"{listed}. I can only quote restaurants, dishes and prices from those results."
        )
    if facts.empty_search or facts.empty_menu or facts.saw_catalogue:
        return UNAVAILABLE_REPLY_TE if telugu else UNAVAILABLE_REPLY
    return UNGROUNDED_REPLY_TE if telugu else UNGROUNDED_REPLY


def _dish_reply(
    facts: TurnFacts,
    request: DishRequest,
    language_code: str | None,
    profile: ProfileContext | None,
    catalogue: CatalogueIndex | None,
    user_message: str = "",
    reply: str = "",
) -> str:
    status = _match_status(facts, request, profile, catalogue, user_message, reply)
    mismatch = _city_mismatched_restaurant(user_message, catalogue, status.city)
    if mismatch is not None and status.city:
        sources = _catalogue_sources(facts, catalogue, status.city)
        extra = _extra_tokens(user_message, request, sources, catalogue)
        established = _established_request_matches(
            facts,
            request,
            profile,
            catalogue,
            status.city,
            extra,
        )
        local = established or status.matches
        if local and not status.diet_blocked and not status.allergen_blocked:
            return _city_mismatch_reply(
                local,
                mismatch,
                status.city,
                language_code,
                user_message,
            )
    if status.matches:
        return _format_dish_matches(
            status.matches,
            request,
            language_code,
            restricted=False,
            user_message=user_message,
        )
    if status.related and not status.diet_blocked and not status.allergen_blocked:
        return _related_reply(status.related, request, language_code, user_message)
    alternatives = []
    if (status.diet_blocked or status.allergen_blocked) and status.local_any:
        alternatives = _relevant_dishes(
            facts,
            request,
            profile,
            catalogue,
            alternatives=True,
            user_message=user_message,
            reply=reply,
        )
    if status.diet_blocked or status.allergen_blocked:
        return _restricted_reply(
            request,
            alternatives,
            language_code,
            profile,
            diet_blocked=status.diet_blocked,
            allergen_blocked=status.allergen_blocked,
            local_unavailable=not status.local_any,
            city=status.city,
            user_message=user_message,
        )
    return _unavailable_reply(
        request,
        language_code,
        profile,
        city=status.city,
        user_message=user_message,
    )


def _relevant_dishes(
    facts: TurnFacts,
    request: DishRequest,
    profile: ProfileContext | None,
    catalogue: CatalogueIndex | None,
    *,
    alternatives: bool,
    user_message: str = "",
    reply: str = "",
    city_override: str | None = None,
    related: bool = False,
) -> list[CatalogueDish]:
    city = city_override or requested_city(
        user_message,
        profile.city if profile is not None else None,
    )
    sources = _catalogue_sources(facts, catalogue, city)
    extra = _extra_tokens(user_message, request, sources, catalogue)
    ranked: list[tuple[tuple[int, int, int, int, str], CatalogueDish]] = []
    seen: set[str] = set()
    mentioned_names = _mentioned_dish_names(reply.lower(), [dish.name for dish in sources]) if reply else set()
    for dish in sources:
        if dish.dish_id in seen or not isinstance(dish.price, int) or dish.price <= 0:
            continue
        if city and dish.city and dish.city != city:
            continue
        if not dish.restaurant_open:
            continue
        if not _catalogue_allowed(dish, profile):
            continue
        if related:
            matched = classify_dish_match(dish.name, dish.veg_type, request, extra) == "related"
        elif alternatives:
            matched = same_category(dish.name, request) and not dish_matches(
                dish.name,
                dish.veg_type,
                request,
                extra,
            )
        else:
            matched = dish_matches(dish.name, dish.veg_type, request, extra)
        if not matched:
            continue
        seen.add(dish.dish_id)
        retrieved = 0 if dish.dish_id in facts.dishes else 1
        mentioned = 0 if dish.dish_id in reply or dish.name.lower() in mentioned_names else 1
        ranked.append(((mentioned, retrieved, *match_rank(dish.name, request, extra)), dish))
    ranked.sort(key=lambda item: item[0])
    return [dish for _rank, dish in ranked[:5]]


def _catalogue_sources(
    facts: TurnFacts,
    catalogue: CatalogueIndex | None,
    city: str | None,
) -> list[CatalogueDish]:
    if catalogue is not None and catalogue.dishes:
        return list(catalogue_dishes_for_city(catalogue, city))
    sources: list[CatalogueDish] = []
    for dish in facts.dishes.values():
        restaurant = facts.restaurants.get(dish.restaurant_id)
        sources.append(
            CatalogueDish(
                dish_id=dish.dish_id,
                name=dish.name,
                restaurant_id=dish.restaurant_id,
                restaurant_name=restaurant.name if restaurant is not None else dish.restaurant_id,
                city=city or "",
                price=dish.price or 0,
                veg_type=dish.veg_type or "",
                jain_friendly=bool(dish.jain_friendly),
                allergens=dish.allergens,
                cuisine=getattr(restaurant, "cuisine", "") if restaurant is not None else "",
                restaurant_open=bool(restaurant is None or restaurant.is_open is not False),
            )
        )
    return sources


def _catalogue_restaurant_names(
    catalogue: CatalogueIndex | None,
    sources: list[CatalogueDish],
) -> list[str]:
    """Recognise restaurant names from the complete catalogue, not one city."""
    names: list[str] = []
    seen: set[str] = set()
    if catalogue is not None:
        for name in catalogue.restaurant_names:
            key = name.strip().lower()
            if key and key not in seen:
                seen.add(key)
                names.append(name)
        for restaurant in catalogue.restaurants_by_id.values():
            key = restaurant.name.strip().lower()
            if key and key not in seen:
                seen.add(key)
                names.append(restaurant.name)
    if names:
        return names
    return [dish.restaurant_name for dish in sources]


def _extra_tokens(
    user_message: str,
    request: DishRequest,
    sources: list[CatalogueDish],
    catalogue: CatalogueIndex | None = None,
) -> tuple[str, ...]:
    return distinctive_tokens(
        user_message,
        [dish.name for dish in sources],
        request,
        _catalogue_restaurant_names(catalogue, sources),
    )


def _named_catalogue_restaurant(
    user_message: str,
    catalogue: CatalogueIndex | None,
) -> CatalogueRestaurant | None:
    if catalogue is None or not catalogue.restaurants_by_id:
        return None
    lowered = normalize_dish_text(user_message)
    named: CatalogueRestaurant | None = None
    named_length = 0
    for restaurant in catalogue.restaurants_by_id.values():
        name = normalize_dish_text(restaurant.name)
        if name and name in lowered and len(name) > named_length:
            named = restaurant
            named_length = len(name)
    return named


def _city_mismatched_restaurant(
    user_message: str,
    catalogue: CatalogueIndex | None,
    city: str | None,
) -> CatalogueRestaurant | None:
    restaurant = _named_catalogue_restaurant(user_message, catalogue)
    if restaurant is None or not city or not restaurant.city or restaurant.city == city:
        return None
    return restaurant


def _established_request_matches(
    facts: TurnFacts,
    request: DishRequest,
    profile: ProfileContext | None,
    catalogue: CatalogueIndex | None,
    city: str | None,
    extra: tuple[str, ...],
) -> list[CatalogueDish]:
    matches: list[CatalogueDish] = []
    seen: set[str] = set()
    for dish_id in facts.dishes:
        dish = None
        if catalogue is not None:
            dish = catalogue.dishes_by_id.get(dish_id)
        if dish is None or dish.dish_id in seen:
            continue
        if city and dish.city and dish.city != city:
            continue
        if not dish.restaurant_open:
            continue
        if not _catalogue_allowed(dish, profile):
            continue
        if not dish_matches(dish.name, dish.veg_type, request, extra):
            continue
        seen.add(dish.dish_id)
        matches.append(dish)
    return matches


def _city_mismatch_reply(
    dishes: list[CatalogueDish],
    restaurant: CatalogueRestaurant,
    city: str,
    language_code: str | None,
    user_message: str,
) -> str:
    listed = "; ".join(_dish_line(dish) for dish in dishes)
    style = reply_style(user_message, language_code)
    if style == "mixed":
        return (
            f"ఆ restaurant {restaurant.city}లో ఉంది, {city}లో కాదు. "
            f"Current catalogueలో available options: {listed}. "
            "Cart లేదా order మారలేదు."
        )
    if language_code == "te-IN":
        return (
            f"ఆ రెస్టారెంట్ {restaurant.city}లో ఉంది, {city}లో కాదు. "
            f"ప్రస్తుత కేటలాగ్‌లో అందుబాటులో ఉన్న ఎంపికలు: {listed}. "
            "కార్ట్ లేదా ఆర్డర్ మారలేదు."
        )
    return (
        f"That restaurant is in {restaurant.city}, not {city}. "
        f"From the current catalogue results: {listed}. "
        "Please choose one of these available options. "
        "Your cart and orders are unchanged. Which dish would you like?"
    )


def _dish_line(dish: CatalogueDish) -> str:
    place = f" in {dish.city}" if dish.city else ""
    return (
        f"{dish.name} ({dish.dish_id}) at {dish.restaurant_name} "
        f"({dish.restaurant_id}){place}, ₹{dish.price}"
    )


def _format_dish_matches(
    dishes: list[CatalogueDish],
    request: DishRequest,
    language_code: str | None,
    *,
    restricted: bool,
    alternative: bool = False,
    user_message: str = "",
) -> str:
    listed = "; ".join(_dish_line(dish) for dish in dishes)
    style = reply_style(user_message, language_code)
    if style == "mixed":
        return (
            f"Current catalogueలో {request.label} matches: {listed}. "
            "ఒకదాన్ని choose చేయండి. Cart లేదా order మారలేదు."
        )
    if language_code == "te-IN":
        if alternative:
            return (
                f"{request.label} ప్రస్తుత కేటలాగ్‌లో సరిపోలేదు. "
                f"సంబంధిత ఎంపికలు: {listed}. కార్ట్ లేదా ఆర్డర్ మారలేదు."
            )
        return (
            f"ప్రస్తుత కేటలాగ్‌లో {request.label} ఫలితాలు: {listed}. "
            "దయచేసి ఒకదాన్ని ఎంచుకోండి. కార్ట్ లేదా ఆర్డర్ మారలేదు."
        )
    if alternative:
        return (
            f"{request.label} is not available in the current catalogue. "
            f"Relevant alternatives: {listed}. Your cart and orders are unchanged."
        )
    return (
        f"From the current catalogue results for {request.label}: {listed}. "
        "Please choose one of these available options. "
        "Your cart and orders are unchanged. Which dish would you like?"
    )


def _related_reply(
    dishes: list[CatalogueDish],
    request: DishRequest,
    language_code: str | None,
    user_message: str = "",
) -> str:
    names = ", ".join(dict.fromkeys(dish.name for dish in dishes))
    listed = "; ".join(_dish_line(dish) for dish in dishes)
    label = request.label
    style = reply_style(user_message, language_code)
    if style == "mixed":
        return (
            f"{label} available కాదు, కానీ {names} listed ఉంది. "
            f"దాన్ని explore చేయాలనుకుంటున్నారా? {listed}. "
            "Cartకి automaticగా add చేయలేదు."
        )
    if language_code == "te-IN":
        return (
            f"{label} అందుబాటులో లేదు, కానీ {names} జాబితాలో ఉంది. "
            f"దాన్ని చూడాలనుకుంటున్నారా? {listed}. "
            "కార్ట్‌కి దాన్ని ఆటోమేటిక్‌గా జోడించలేదు."
        )
    verb = "is" if len(dishes) == 1 and "," not in names else "are"
    return (
        f"{label} is not available, but {names} {verb} listed. "
        f"Would you like to explore it? {listed}. "
        "Your cart and orders are unchanged."
    )


def _restricted_reply(
    request: DishRequest,
    alternatives: list[CatalogueDish],
    language_code: str | None,
    profile: ProfileContext | None,
    *,
    diet_blocked: bool = False,
    allergen_blocked: bool = False,
    local_unavailable: bool = False,
    city: str | None = None,
    user_message: str = "",
) -> str:
    diet = profile.diet if profile is not None and profile.diet else "saved"
    allergens = ", ".join(profile.allergens) if profile is not None and profile.allergens else ""
    style = reply_style(user_message, language_code)
    parts: list[str] = []
    if style == "mixed":
        if diet_blocked:
            diet_label = "vegetarian" if diet == "veg" else diet
            parts.append(
                f"మీ profile diet {diet_label}గా set ఉంది, కాబట్టి {request.label} recommend చేయలేను."
            )
        if allergen_blocked:
            detail = f" ({allergens})" if allergens else ""
            parts.append(
                f"మీ saved allergen restriction{detail} వల్ల {request.label} safe కాదు."
            )
        if local_unavailable and city:
            parts.append(f"Also, {request.label} {city} catalogueలో listed కాదు.")
        text = " ".join(parts) or f"{request.label} recommend చేయలేను."
        if alternatives:
            listed = "; ".join(_dish_line(dish) for dish in alternatives)
            return f"{text} Suitable alternatives: {listed}."
        return f"{text} Suitable alternative దొరకలేదు."
    if language_code == "te-IN":
        if diet_blocked:
            diet_label = "శాకాహారం" if diet == "veg" else diet
            parts.append(
                f"మీ ప్రొఫైల్ ఆహార నియమం {diet_label}, కాబట్టి {request.label} సిఫార్సు చేయలేను."
            )
        if allergen_blocked:
            detail = f" ({allergens})" if allergens else ""
            parts.append(
                f"మీ సేవ్ చేసిన అలర్జీ నియమం{detail} వల్ల {request.label} సిఫార్సు చేయలేను."
            )
        if local_unavailable and city:
            parts.append(f"అలాగే, {city} కేటలాగ్‌లో {request.label} అందుబాటులో లేదు.")
        text = " ".join(parts) or f"{request.label} సిఫార్సు చేయలేను."
        if alternatives:
            listed = "; ".join(_dish_line(dish) for dish in alternatives)
            return f"{text} సరిపోయే ప్రత్యామ్నాయాలు: {listed}."
        return f"{text} సరిపోయే ప్రత్యామ్నాయం దొరకలేదు."
    if diet_blocked:
        diet_label = "vegetarian" if diet == "veg" else diet
        parts.append(
            f"Your profile diet is set to {diet_label}, so I cannot recommend {request.label}."
        )
    if allergen_blocked:
        detail = f" ({allergens})" if allergens else ""
        parts.append(
            f"Your saved allergen restriction{detail} means {request.label} is not safe to recommend."
        )
    if local_unavailable and city:
        parts.append(
            f"Also, {request.label} is not available in the {city} catalogue."
        )
    text = " ".join(parts) or f"I cannot recommend {request.label}."
    if alternatives:
        listed = "; ".join(_dish_line(dish) for dish in alternatives)
        return f"{text} Suitable alternatives: {listed}."
    return f"{text} No suitable alternative was found."


def _unavailable_reply(
    request: DishRequest | None,
    language_code: str | None,
    profile: ProfileContext | None,
    city: str | None = None,
    user_message: str = "",
) -> str:
    label = request.label if request is not None else "That dish"
    place = f" in {city}" if city else ""
    style = reply_style(user_message, language_code)
    if style == "mixed":
        local = f" {city} catalogueలో" if city else " current catalogueలో"
        return (
            f"{label}{local} available కాదు. "
            "Unrelated menu items recommend చేయను."
        )
    if language_code == "te-IN":
        local = f" {city} కేటలాగ్‌లో" if city else " ప్రస్తుత కేటలాగ్‌లో"
        return (
            f"{label}{local} అందుబాటులో లేదు. "
            "సంబంధం లేని మెనూ అంశాలను సిఫార్సు చేయను."
        )
    return (
        f"{label} is not available in the current catalogue{place}. "
        "I will not recommend unrelated menu items."
    )


def _clarification_reply(language_code: str | None, user_message: str = "") -> str:
    style = reply_style(user_message, language_code)
    if style == "mixed":
        return "ఏ dish కావాలో clearly చెప్పండి. Random menu items recommend చేయను."
    if language_code == "te-IN":
        return "ఏ వంటకం కావాలో స్పష్టంగా చెప్పండి. మెనూలోని యాదృచ్ఛిక అంశాలను సిఫార్సు చేయను."
    return "Which dish would you like? I will not recommend arbitrary menu items."


def _asks_clarification(reply: str) -> bool:
    lowered = reply.lower()
    return "?" in reply or "which dish" in lowered or "ఏ వంటకం" in reply


def _catalogue_request(message: str, catalogue: CatalogueIndex | None) -> DishRequest | None:
    if catalogue is None:
        return dish_request(message)
    return dish_request(
        message,
        [dish.name for dish in catalogue.dishes],
        list(catalogue.restaurant_names),
    )


@dataclass(frozen=True)
class _MatchStatus:
    matches: list[CatalogueDish]
    local_any: list[CatalogueDish]
    related: list[CatalogueDish]
    diet_blocked: bool
    allergen_blocked: bool
    city: str | None


def _diet_allows(dish: CatalogueDish, profile: ProfileContext | None) -> bool:
    if profile is None:
        return True
    return dish_allowed(
        diet=profile.diet,
        profile_allergens=(),
        veg_type=dish.veg_type,
        jain_friendly=dish.jain_friendly,
        dish_allergens=(),
    )


def _allergen_allows(dish: CatalogueDish, profile: ProfileContext | None) -> bool:
    if profile is None or not profile.allergens:
        return True
    return not (set(profile.allergens) & set(dish.allergens))


def _match_status(
    facts: TurnFacts,
    request: DishRequest,
    profile: ProfileContext | None,
    catalogue: CatalogueIndex | None,
    user_message: str,
    reply: str = "",
) -> _MatchStatus:
    city = requested_city(user_message, profile.city if profile is not None else None)
    matches = _relevant_dishes(
        facts,
        request,
        profile,
        catalogue,
        alternatives=False,
        user_message=user_message,
        reply=reply,
    )
    local_any = _relevant_dishes(
        facts,
        request,
        None,
        catalogue,
        alternatives=False,
        user_message=user_message,
        reply=reply,
        city_override=city,
    )
    related = _relevant_dishes(
        facts,
        request,
        profile,
        catalogue,
        alternatives=False,
        user_message=user_message,
        reply=reply,
        related=True,
    )
    sources = catalogue.dishes if catalogue is not None else ()
    extra = _extra_tokens(user_message, request, list(sources), catalogue)
    global_matches = [
        dish
        for dish in sources
        if dish_matches(dish.name, dish.veg_type, request, extra)
    ]
    diet_ok_matches = [dish for dish in global_matches if _diet_allows(dish, profile)]
    diet_blocked = bool(global_matches) and not diet_ok_matches
    allergen_blocked = bool(diet_ok_matches) and not any(
        _allergen_allows(dish, profile) for dish in diet_ok_matches
    )
    if profile is None:
        diet_blocked = False
        allergen_blocked = False
    return _MatchStatus(
        matches=matches,
        local_any=local_any,
        related=related,
        diet_blocked=diet_blocked,
        allergen_blocked=allergen_blocked,
        city=city,
    )


def _restriction_blocks(
    request: DishRequest,
    profile: ProfileContext | None,
    catalogue: CatalogueIndex | None,
    user_message: str,
) -> bool:
    status = _match_status(TurnFacts(), request, profile, catalogue, user_message)
    return status.diet_blocked or status.allergen_blocked


def _dish_reply_invalid(
    reply: str,
    facts: TurnFacts,
    request: DishRequest,
    profile: ProfileContext | None,
    catalogue: CatalogueIndex,
    user_message: str,
) -> bool:
    sources = _catalogue_sources(facts, catalogue, requested_city(user_message, profile.city if profile else None))
    extra = _extra_tokens(user_message, request, sources, catalogue)
    mentioned = _mentioned_dishes(reply, facts, sources)
    for dish in mentioned:
        if not _catalogue_allowed(dish, profile):
            return True
        if classify_dish_match(dish.name, dish.veg_type, request, extra) == "related":
            if not _explains_unavailable(reply):
                return True
            continue
        if not dish_matches(dish.name, dish.veg_type, request, extra):
            return True
    status = _match_status(facts, request, profile, catalogue, user_message, reply)
    explained = _explains_limit(reply)
    if status.related and not status.matches and not status.diet_blocked and not status.allergen_blocked:
        mentioned_related = any(dish.name.lower() in reply.lower() for dish in status.related)
        return not mentioned_related or not _explains_unavailable(reply)
    if (status.diet_blocked or status.allergen_blocked) and not status.local_any:
        city_missing = bool(status.city) and status.city not in reply
        return (
            not _explains_restriction(reply, status)
            or not _explains_unavailable(reply)
            or city_missing
        )
    if status.diet_blocked or status.allergen_blocked:
        return not _explains_restriction(reply, status) or _explains_unavailable(reply)
    if not status.matches and not status.related:
        if _claims_restriction(reply):
            return True
        return not _explains_unavailable(reply)
    return not status.matches and not explained


def _mentioned_dishes(
    reply: str,
    facts: TurnFacts,
    sources: list[CatalogueDish],
) -> list[CatalogueDish]:
    lowered = reply.lower()
    found: list[CatalogueDish] = []
    seen: set[str] = set()
    mentioned_names = _mentioned_dish_names(lowered, [dish.name for dish in sources])
    for dish in sources:
        if dish.dish_id in seen:
            continue
        if dish.dish_id in reply or dish.name.lower() in mentioned_names:
            seen.add(dish.dish_id)
            found.append(dish)
    for fact in facts.dishes.values():
        if fact.dish_id in seen:
            continue
        if fact.dish_id in reply or fact.name.lower() in lowered:
            seen.add(fact.dish_id)
            found.append(
                CatalogueDish(
                    dish_id=fact.dish_id,
                    name=fact.name,
                    restaurant_id=fact.restaurant_id,
                    restaurant_name=fact.restaurant_id,
                    city="",
                    price=fact.price or 0,
                    veg_type=fact.veg_type or "",
                    jain_friendly=bool(fact.jain_friendly),
                    allergens=fact.allergens,
                )
            )
    return found


def _constraint_reply_valid(
    reply: str,
    constraints: object,
    catalogue: CatalogueIndex,
    profile: ProfileContext | None,
) -> bool:
    lowered = reply.lower()
    if getattr(constraints, "restaurant_missing", False):
        name = str(getattr(constraints, "restaurant_name", "") or "").lower()
        return (
            bool(name)
            and name in lowered
            and ("not available" in lowered or "unavailable" in lowered)
            and "which restaurant" in lowered
        )
    mentioned = _mentioned_dishes(reply, TurnFacts(), list(catalogue.dishes))
    if mentioned:
        return all(
            dish_satisfies_constraints(dish, constraints, profile) for dish in mentioned
        )
    if (
        getattr(constraints, "cuisine", None)
        or getattr(constraints, "dessert", False)
        or getattr(constraints, "dish_tokens", ())
        or getattr(constraints, "jain_food", False)
        or getattr(constraints, "dinner", False)
        or getattr(constraints, "jain_lunch", False)
    ):
        return (
            "not available" in lowered
            or "unavailable" in lowered
            or "cannot recommend" in lowered
            or "no " in lowered
        )
    return False


def _mentioned_dish_names(lowered: str, names: list[str]) -> set[str]:
    remaining = lowered
    mentioned: set[str] = set()
    for name in sorted({item.strip() for item in names if item.strip()}, key=len, reverse=True):
        needle = name.lower()
        if needle in remaining:
            mentioned.add(needle)
            remaining = remaining.replace(needle, " ")
    return mentioned


def _explains_limit(reply: str) -> bool:
    lowered = reply.lower()
    return (
        "not available" in lowered
        or "unavailable" in lowered
        or "diet" in lowered
        or "restriction" in lowered
        or "allergen" in lowered
        or "అందుబాటులో లేదు" in reply
        or "available కాదు" in reply
        or "ఆహార" in reply
        or "అలర్జీ" in reply
        or "allergen" in reply.lower()
    )


def _explains_unavailable(reply: str) -> bool:
    lowered = reply.lower()
    return (
        "not available" in lowered
        or "unavailable" in lowered
        or "not listed" in lowered
        or "available కాదు" in reply
        or "listed కాదు" in reply
        or "అందుబాటులో లేదు" in reply
    )


def _claims_restriction(reply: str) -> bool:
    lowered = reply.lower()
    return (
        "diet" in lowered
        or "vegetarian" in lowered
        or "allergen" in lowered
        or "restriction" in lowered
        or "ఆహార" in reply
        or "శాకాహార" in reply
        or "అలర్జీ" in reply
    )


def _explains_restriction(reply: str, status: _MatchStatus) -> bool:
    lowered = reply.lower()
    diet_ok = (not status.diet_blocked) or (
        "diet" in lowered
        or "vegetarian" in lowered
        or "profile" in lowered
        or "శాకాహార" in reply
        or "ప్రొఫైల్" in reply
        or "ఆహార" in reply
    )
    allergen_ok = (not status.allergen_blocked) or (
        "allergen" in lowered or "అలర్జీ" in reply
    )
    return diet_ok and allergen_ok


def _catalogue_allowed(dish: CatalogueDish, profile: ProfileContext | None) -> bool:
    if profile is None:
        return True
    return dish_allowed(
        diet=profile.diet,
        profile_allergens=profile.allergens,
        veg_type=dish.veg_type,
        jain_friendly=dish.jain_friendly,
        dish_allergens=dish.allergens,
    )


def _fact_allowed(
    dish: DishFact,
    profile: ProfileContext | None,
    catalogue: CatalogueIndex | None = None,
) -> bool:
    if profile is None:
        return True
    official = None
    if catalogue is not None:
        official = next((item for item in catalogue.dishes if item.dish_id == dish.dish_id), None)
    veg_type = official.veg_type if official is not None else dish.veg_type
    jain_friendly = official.jain_friendly if official is not None else dish.jain_friendly
    allergens = official.allergens if official is not None else dish.allergens
    if not veg_type:
        return profile.diet in {None, "nonveg"} and not (set(profile.allergens) & set(allergens))
    if profile.diet == "jain" and jain_friendly is not True:
        return False
    return dish_allowed(
        diet=profile.diet,
        profile_allergens=profile.allergens,
        veg_type=veg_type,
        jain_friendly=bool(jain_friendly),
        dish_allergens=allergens,
    )


@contextmanager
def _session(app: ASGIApp) -> Iterator[Session]:
    overrides = getattr(app, "dependency_overrides", {})
    provider = overrides.get(get_db, get_db)
    generator = provider()
    session = next(generator)
    try:
        yield session
    finally:
        generator.close()
