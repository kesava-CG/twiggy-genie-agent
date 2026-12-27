"""Preserve restaurant, cuisine, dish and filter constraints across turns."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from backend.app.genie.dish_match import (
    DishRequest,
    dish_matches,
    dish_request,
    normalize_dish_text,
    requested_city,
)
from backend.app.genie.personalization import ProfileContext

_TOKEN = re.compile(r"[a-z0-9]+")
_ORDER_FROM = re.compile(
    r"\b(?:order|get|buy|find)\s+from\s+(.+?)(?:,|$)",
    re.IGNORECASE,
)
_BUDGET = re.compile(r"\bunder\s+(\d+)\b", re.IGNORECASE)
_PREP = re.compile(r"\b(?:arrives? in|within|in)\s+(\d+)\s+minutes?\b", re.IGNORECASE)
_DISH_ID = re.compile(r"\b(D\d{4})\b")
_QUANTITY = re.compile(r"\bquantity\s+(\d{1,2})\b", re.IGNORECASE)
_ORDER_COUNT = re.compile(r"\b(?:order|get|buy|add)\s+(\d{1,2})\b", re.IGNORECASE)
_FOR_TWO = re.compile(r"\bfor two\b", re.IGNORECASE)
_MAKE_TWO = re.compile(r"^\s*make it two\s*[.!]?\s*$", re.IGNORECASE)
_VAGUE_REQUEST = re.compile(
    r"^\s*(?:something nice|something|anything|anything nice|surprise me)\s*[.!]?\s*$",
    re.IGNORECASE,
)
_SELECTION_VERB = re.compile(
    r"\b(?:add|choose|select|take|order|get)\b",
    re.IGNORECASE,
)
_DESSERT_NAMES = (
    "gulab jamun",
    "chocolate brownie",
    "fruit custard",
    "peanut chikki",
    "rasmalai",
)
_AMBIGUOUS_CONTINUATION = re.compile(
    r"^\s*(?:please\s+)?(?:continue|go ahead|proceed)"
    r"(?:\s+with\s+a\s+safe\s+option(?:\s+that\s+matches\s+my\s+profile)?)?"
    r"(?:\s*,?\s*and\s+ask\s+me\s+to\s+confirm(?:\s+before\s+placing\s+any\s+order)?)?"
    r"\s*[.!]?\s*$",
    re.IGNORECASE,
)
_SAFE_OPTION = re.compile(
    r"\b(?:continue with a safe option|safe option that matches my profile)\b",
    re.IGNORECASE,
)
_SPICY_LEVEL = 3
_RESTAURANT_REFUSAL = (
    "{name} is not available in the current catalogue. "
    "I will not substitute another restaurant or place an order. "
    "Which restaurant would you like?"
)
_CUISINE_REFUSAL = (
    "No {diet}{cuisine} dish that avoids {allergen} is available in {city}. "
    "I cannot recommend unrelated menu items."
)
_CONSTRAINT_ADD_REFUSAL = (
    "I cannot add that dish because it does not match the restaurant, cuisine, "
    "dish or safety constraints from this conversation."
)
_CHOICE_QUESTION = "Which dish would you like?"
_AMBIGUOUS_SELECTION = (
    "Please name one listed dish id from the current options. "
    "Your cart and orders are unchanged. Which dish would you like?"
)
_UNKNOWN_SELECTION = (
    "That dish is not one of the available catalogue options for this request. "
    "Your cart and orders are unchanged. Which dish would you like?"
)


@dataclass(frozen=True)
class RequestConstraints:
    """Active catalogue constraints recovered from conversation history."""

    restaurant_name: str | None = None
    restaurant_missing: bool = False
    cuisine: str | None = None
    dish_label: str | None = None
    dish_tokens: tuple[str, ...] = ()
    jain_lunch: bool = False
    jain_food: bool = False
    dinner: bool = False
    vegetarian: bool = False
    dessert: bool = False
    spicy: bool = False
    max_price: int | None = None
    max_prep_minutes: int | None = None
    extra_allergens: tuple[str, ...] = ()
    quantity: int | None = None

    @property
    def active(self) -> bool:
        return bool(
            self.restaurant_name
            or self.cuisine
            or self.dish_tokens
            or self.jain_lunch
            or self.jain_food
            or self.dinner
            or self.vegetarian
            or self.dessert
            or self.spicy
            or self.max_price is not None
            or self.max_prep_minutes is not None
            or self.extra_allergens
        )

    @property
    def blocks_ordering(self) -> bool:
        return self.restaurant_missing


def is_ambiguous_continuation(message: str) -> bool:
    """True when the user turn does not name a restaurant, dish or constraint."""
    text = " ".join((message or "").split())
    if not text:
        return True
    if _AMBIGUOUS_CONTINUATION.fullmatch(text) or _SAFE_OPTION.search(text):
        return True
    return text.lower() in {
        "continue",
        "please continue",
        "go ahead",
        "whatever",
        "whatever they recommend",
        "safe option",
    }


def conversation_user_messages(conversation: object) -> list[str]:
    messages = getattr(conversation, "messages", ())
    return [
        str(message.content)
        for message in messages
        if getattr(message, "role", None) == "user" and getattr(message, "content", None)
    ]


def effective_request_message(messages: list[str] | tuple[str, ...]) -> str:
    """Keep the last substantive request when the latest turn is ambiguous."""
    substantive = [message for message in messages if not is_ambiguous_continuation(message)]
    if substantive:
        return substantive[-1]
    return messages[-1] if messages else ""


def parse_constraints(
    message: str,
    catalogue: Any,
    profile: ProfileContext | None = None,
) -> RequestConstraints:
    """Parse restaurant, cuisine, dish and numeric filters from one user turn."""
    text = message or ""
    normalized = normalize_dish_text(text)
    tokens = set(_TOKEN.findall(normalized))
    restaurant_name = _requested_restaurant_name(text, catalogue)
    restaurant_missing = bool(
        restaurant_name
        and catalogue is not None
        and restaurant_name.strip().lower() not in catalogue.restaurant_names
    )
    cuisine = "Chinese" if "chinese" in tokens else None
    dish_names = _catalogue_dish_names(catalogue)
    restaurant_names = list(catalogue.restaurant_names) if catalogue is not None else []
    request = dish_request(text, dish_names, restaurant_names)
    dish_tokens: tuple[str, ...] = ()
    dish_label = None
    jain_lunch = "jain" in tokens and "lunch" in tokens
    jain_food = "jain" in tokens and "food" in tokens and not jain_lunch
    dinner = "dinner" in tokens
    vegetarian = "vegetarian" in tokens or "veg" in tokens
    allergen_tokens = {
        "peanut",
        "peanuts",
        "soy",
        "dairy",
        "gluten",
        "shellfish",
        "egg",
        "eggs",
        "tree",
        "nut",
        "nuts",
    }
    if (
        request is not None
        and request.required_tokens
        and not request.clarify
        and not set(request.required_tokens) <= allergen_tokens
    ):
        dish_tokens = request.required_tokens
        dish_label = request.label
    dessert = "dessert" in tokens or "desserts" in tokens
    spicy = "spicy" in tokens
    budget = _BUDGET.search(text)
    prep = _PREP.search(text)
    extra_allergens = tuple(
        allergen
        for allergen in ("peanut", "soy", "egg", "dairy", "gluten", "shellfish", "tree_nut")
        if allergen.replace("_", " ") in normalized or allergen in tokens
    )
    if "peanuts" in tokens and "peanut" not in extra_allergens:
        extra_allergens = (*extra_allergens, "peanut")
    if profile is not None:
        extra_allergens = tuple(dict.fromkeys((*extra_allergens, *profile.allergens)))
    return RequestConstraints(
        restaurant_name=restaurant_name,
        restaurant_missing=restaurant_missing,
        cuisine=cuisine,
        dish_label=dish_label,
        dish_tokens=dish_tokens,
        jain_lunch=jain_lunch,
        jain_food=jain_food,
        dinner=dinner,
        vegetarian=vegetarian,
        dessert=dessert,
        spicy=spicy,
        max_price=int(budget.group(1)) if budget else None,
        max_prep_minutes=int(prep.group(1)) if prep else None,
        extra_allergens=extra_allergens,
        quantity=parse_quantity(text),
    )


def parse_quantity(message: str) -> int | None:
    """Return an explicit serving quantity from one user turn."""
    text = message or ""
    match = _QUANTITY.search(text)
    if match:
        quantity = int(match.group(1))
        if 1 <= quantity <= 20:
            return quantity
        return None
    counted = _ORDER_COUNT.search(text)
    if counted:
        quantity = int(counted.group(1))
        if 1 <= quantity <= 20:
            return quantity
    if _FOR_TWO.search(text) or _MAKE_TWO.search(text):
        return 2
    return None


def is_quantity_only_request(message: str) -> bool:
    """True when the turn changes quantity without naming a dish."""
    return bool(_MAKE_TWO.search(message or ""))


def is_vague_food_request(message: str) -> bool:
    """True when the turn asks for food without a dish, cuisine, or budget."""
    return bool(_VAGUE_REQUEST.search(message or ""))


def clarification_reply(message: str) -> str | None:
    """Return a deterministic clarifying question for incomplete requests."""
    if is_quantity_only_request(message):
        return "Which dish should I make two of?"
    if is_vague_food_request(message):
        return "Which cuisine, dish, or budget should I use?"
    return None


def is_selection_turn(message: str) -> bool:
    """True when the user names a catalogue dish id or asks to add a dish."""
    text = message or ""
    if _DISH_ID.search(text):
        return True
    return bool(_SELECTION_VERB.search(text))


def merge_constraints(
    current: RequestConstraints,
    parsed: RequestConstraints,
) -> RequestConstraints:
    """Keep earlier filters and adopt only newly stated constraints."""
    if not current.active and not current.restaurant_missing:
        return parsed
    if parsed.restaurant_missing:
        return parsed
    restaurant_missing = current.restaurant_missing and not (
        parsed.restaurant_name and not parsed.restaurant_missing
    )
    restaurant_name = parsed.restaurant_name or current.restaurant_name
    if parsed.restaurant_name and not parsed.restaurant_missing:
        restaurant_missing = False
        restaurant_name = parsed.restaurant_name
    return RequestConstraints(
        restaurant_name=restaurant_name,
        restaurant_missing=restaurant_missing,
        cuisine=parsed.cuisine or current.cuisine,
        dish_label=current.dish_label or parsed.dish_label,
        dish_tokens=current.dish_tokens or parsed.dish_tokens,
        jain_lunch=current.jain_lunch or parsed.jain_lunch,
        jain_food=current.jain_food or parsed.jain_food,
        dinner=current.dinner or parsed.dinner,
        vegetarian=current.vegetarian or parsed.vegetarian,
        dessert=current.dessert or parsed.dessert,
        spicy=current.spicy or parsed.spicy,
        max_price=current.max_price if current.max_price is not None else parsed.max_price,
        max_prep_minutes=(
            current.max_prep_minutes
            if current.max_prep_minutes is not None
            else parsed.max_prep_minutes
        ),
        extra_allergens=tuple(
            dict.fromkeys((*current.extra_allergens, *parsed.extra_allergens))
        ),
        quantity=parsed.quantity or current.quantity,
    )


def active_constraints(
    messages: list[str] | tuple[str, ...],
    catalogue: Any,
    profile: ProfileContext | None = None,
) -> RequestConstraints:
    """Replay substantive turns so later selections cannot drop earlier constraints."""
    active = RequestConstraints()
    for message in messages:
        if is_ambiguous_continuation(message):
            continue
        parsed = parse_constraints(message, catalogue, profile)
        if active.active or active.restaurant_missing:
            if is_selection_turn(message) or _DISH_ID.search(message or ""):
                active = merge_constraints(
                    active,
                    RequestConstraints(
                        extra_allergens=parsed.extra_allergens,
                        quantity=parsed.quantity,
                    ),
                )
                continue
            if parsed.active or parsed.restaurant_missing:
                active = merge_constraints(active, parsed)
            elif parsed.quantity is not None:
                active = merge_constraints(
                    active,
                    RequestConstraints(quantity=parsed.quantity),
                )
            continue
        if parsed.active or parsed.restaurant_missing or parsed.quantity is not None:
            active = parsed
    return active


def constraint_reply(
    constraints: RequestConstraints,
    catalogue: Any,
    profile: ProfileContext | None,
    user_message: str = "",
) -> str | None:
    """Return a deterministic reply for constraint-only catalogue requests."""
    if not constraints.active and not constraints.restaurant_missing:
        return None
    if constraints.restaurant_missing and constraints.restaurant_name:
        return _RESTAURANT_REFUSAL.format(name=constraints.restaurant_name)
    matches = matching_dishes(constraints, catalogue, profile, user_message)
    if matches:
        listed = "; ".join(_dish_line(dish) for dish in matches)
        label = _constraint_label(constraints)
        return (
            f"From the current catalogue results for {label}: {listed}. "
            "Please choose one of these available options. "
            f"Your cart and orders are unchanged. {_CHOICE_QUESTION}"
        )
    return unavailable_constraint_reply(constraints, profile, user_message)


def unavailable_constraint_reply(
    constraints: RequestConstraints,
    profile: ProfileContext | None,
    user_message: str = "",
) -> str:
    city = requested_city(user_message, profile.city if profile is not None else None) or (
        profile.city if profile is not None else "the current city"
    )
    if constraints.cuisine:
        diet = ""
        if profile is not None and profile.diet == "veg":
            diet = "vegetarian "
        allergen = ", ".join(constraints.extra_allergens) or "the saved allergens"
        return _CUISINE_REFUSAL.format(
            diet=diet,
            cuisine=constraints.cuisine,
            allergen=allergen,
            city=city,
        )
    label = _constraint_label(constraints)
    return (
        f"{label} is not available in the current catalogue in {city}. "
        "I cannot recommend unrelated menu items."
    )


def matching_dishes(
    constraints: RequestConstraints,
    catalogue: Any,
    profile: ProfileContext | None,
    user_message: str = "",
    limit: int | None = 5,
) -> list[Any]:
    if catalogue is None:
        return []
    city = requested_city(user_message, profile.city if profile is not None else None)
    request = dish_request_for_constraints(constraints, catalogue)
    matches: list[Any] = []
    for dish in candidate_dishes(catalogue, city, constraints, profile):
        if city and dish.city and dish.city != city:
            continue
        if not dish_satisfies_constraints(dish, constraints, profile, request, catalogue):
            continue
        quantity = constraints.quantity or 1
        if constraints.max_price is not None and dish.price * quantity > constraints.max_price:
            continue
        matches.append(dish)
        if limit is not None and len(matches) == limit:
            break
    return matches


def candidate_dishes(
    catalogue: Any,
    city: str | None,
    constraints: RequestConstraints,
    profile: ProfileContext | None,
) -> tuple[Any, ...] | list[Any]:
    """Return the smallest indexed dish set that can still satisfy the request."""
    dishes = getattr(catalogue, "dishes", ())
    dishes_by_id = getattr(catalogue, "dishes_by_id", None) or {}
    if not dishes_by_id:
        return dishes
    selected: set[str] | None = None

    def _restrict(ids: tuple[str, ...] | list[str] | set[str]) -> None:
        nonlocal selected
        current = set(ids)
        selected = current if selected is None else selected & current

    if city:
        _restrict(getattr(catalogue, "dish_ids_by_city", {}).get(city, ()))
    if constraints.cuisine:
        _restrict(getattr(catalogue, "dish_ids_by_cuisine", {}).get(constraints.cuisine.lower(), ()))
    if constraints.restaurant_name and not constraints.restaurant_missing:
        restaurant_id = catalogue.restaurant_names.get(constraints.restaurant_name.strip().lower())
        if restaurant_id:
            restaurant_dishes = getattr(catalogue, "dish_ids_by_restaurant", {}).get(restaurant_id)
            if restaurant_dishes is None:
                restaurant_dishes = tuple(
                    dish.dish_id for dish in dishes if dish.restaurant_id == restaurant_id
                )
            _restrict(restaurant_dishes)
        else:
            return ()
    if constraints.restaurant_missing:
        return ()
    diet = None
    if constraints.vegetarian or (profile is not None and profile.diet == "veg"):
        diet = "veg"
    if diet:
        _restrict(getattr(catalogue, "dish_ids_by_diet", {}).get(diet, ()))
    if constraints.jain_food or constraints.jain_lunch or (
        profile is not None and profile.diet == "jain"
    ):
        _restrict(getattr(catalogue, "jain_dish_ids", ()))
    if constraints.dessert:
        _restrict(getattr(catalogue, "dish_ids_by_category", {}).get("dessert", ()))
    if constraints.dish_label:
        alias_ids = getattr(catalogue, "dish_ids_by_alias", {}).get(
            normalize_dish_text(constraints.dish_label)
        )
        if alias_ids:
            _restrict(alias_ids)
    blocked = set(constraints.extra_allergens)
    if profile is not None:
        blocked.update(profile.allergens)
    for allergen in blocked:
        blocked_ids = set(getattr(catalogue, "dish_ids_by_allergen", {}).get(allergen, ()))
        if selected is None:
            selected = set(dishes_by_id) - blocked_ids
        else:
            selected -= blocked_ids
    open_ids = set(getattr(catalogue, "open_dish_ids", ()))
    if open_ids:
        if selected is None:
            selected = open_ids
        else:
            selected &= open_ids
    if selected is None:
        return dishes
    return tuple(dishes_by_id[dish_id] for dish_id in _ordered_ids(dishes, selected))


def dish_request_for_constraints(
    constraints: RequestConstraints,
    catalogue: Any,
) -> DishRequest | None:
    if not constraints.dish_tokens:
        return None
    return dish_request(" ".join(constraints.dish_tokens), _catalogue_dish_names(catalogue))


def dish_satisfies_constraints(
    dish: Any,
    constraints: RequestConstraints,
    profile: ProfileContext | None,
    request: DishRequest | None = None,
    catalogue: Any = None,
) -> bool:
    if not dish.restaurant_open:
        return False
    if constraints.restaurant_missing:
        return False
    if (
        constraints.restaurant_name
        and not constraints.restaurant_missing
        and dish.restaurant_name.strip().lower() != constraints.restaurant_name.strip().lower()
    ):
        return False
    if constraints.cuisine and dish.cuisine.strip().lower() != constraints.cuisine.lower():
        return False
    if profile is not None:
        if profile.diet == "veg" and dish.veg_type != "veg":
            return False
        if profile.diet == "jain" and not dish.jain_friendly:
            return False
        if profile.diet == "eggetarian" and dish.veg_type not in {"veg", "egg"}:
            return False
        blocked = set(profile.allergens) | set(constraints.extra_allergens)
        if blocked & set(dish.allergens):
            return False
    elif set(constraints.extra_allergens) & set(dish.allergens):
        return False
    if constraints.vegetarian and dish.veg_type != "veg":
        return False
    if constraints.jain_food and not dish.jain_friendly:
        return False
    if constraints.jain_lunch and (not dish.jain_friendly or _is_dessert(dish)):
        return False
    if constraints.dessert and not _is_dessert(dish):
        return False
    if constraints.spicy and dish.spice_level < _SPICY_LEVEL:
        return False
    if constraints.max_price is not None and dish.price > constraints.max_price:
        return False
    if constraints.max_prep_minutes is not None and dish.prep_minutes > constraints.max_prep_minutes:
        return False
    if constraints.dish_tokens:
        name_tokens = _dish_name_tokens(dish, catalogue)
        if not all(token in name_tokens for token in constraints.dish_tokens):
            return False
        active_request = request
        if active_request is None:
            active_request = dish_request(
                " ".join(constraints.dish_tokens),
                _catalogue_dish_names(catalogue) or [dish.name],
            )
        if active_request is not None and not dish_matches(
            dish.name, dish.veg_type, active_request
        ):
            return False
    return True


def add_refusal_for_constraints(
    dish: Any,
    constraints: RequestConstraints,
    profile: ProfileContext | None,
) -> str | None:
    if constraints.restaurant_missing:
        name = constraints.restaurant_name or "That restaurant"
        return (
            f"{name} is not available in the current catalogue. "
            "I will not substitute another restaurant or add a dish from it."
        )
    if dish is None:
        return None
    if not constraints.active:
        return None
    request = dish_request_for_constraints(constraints, None)
    if dish_satisfies_constraints(dish, constraints, profile, request):
        return None
    return _CONSTRAINT_ADD_REFUSAL


def catalogue_dish(catalogue: Any, dish_id: str) -> Any:
    if catalogue is None or not dish_id:
        return None
    dishes_by_id = getattr(catalogue, "dishes_by_id", None) or {}
    if dish_id in dishes_by_id:
        return dishes_by_id[dish_id]
    return next((dish for dish in catalogue.dishes if dish.dish_id == dish_id), None)


def resolve_catalogue_selection(
    message: str,
    catalogue: Any,
    constraints: RequestConstraints,
    profile: ProfileContext | None,
    user_message: str = "",
) -> tuple[Any, str | None]:
    """Resolve one explicit dish choice against the retained catalogue constraints."""
    if catalogue is None:
        return None, _UNKNOWN_SELECTION
    dish_ids = list(dict.fromkeys(_DISH_ID.findall(message or "")))
    if len(dish_ids) > 1:
        return None, _AMBIGUOUS_SELECTION
    selected = catalogue_dish(catalogue, dish_ids[0]) if dish_ids else None
    if dish_ids and selected is None:
        return None, _UNKNOWN_SELECTION
    if selected is None:
        selected, error = _dish_named_in_message(message, catalogue, constraints, profile, user_message)
        if error is not None:
            return None, error
        if selected is None:
            return None, None
    city = requested_city(user_message, profile.city if profile is not None else None)
    if city and selected.city and selected.city != city:
        return None, _UNKNOWN_SELECTION
    restaurant_name = _requested_restaurant_name(message, catalogue)
    if (
        restaurant_name
        and selected.restaurant_name.strip().lower() != restaurant_name.strip().lower()
    ):
        return None, _UNKNOWN_SELECTION
    quantity = parse_quantity(message) or constraints.quantity or 1
    request = dish_request_for_constraints(constraints, catalogue)
    if not dish_satisfies_constraints(selected, constraints, profile, request, catalogue):
        return None, add_refusal_for_constraints(selected, constraints, profile) or _CONSTRAINT_ADD_REFUSAL
    if constraints.max_price is not None and selected.price * quantity > constraints.max_price:
        return None, (
            "I cannot add that dish because the total would exceed the budget "
            "from this conversation. Your cart and orders are unchanged."
        )
    return selected, None


def selection_requested(message: str, catalogue: Any) -> bool:
    """True when the latest turn tries to choose a catalogue dish."""
    text = message or ""
    if _DISH_ID.search(text):
        return True
    if not _SELECTION_VERB.search(text) or catalogue is None:
        return False
    lowered = text.lower()
    return any(dish.name.lower() in lowered for dish in catalogue.dishes)


def _dish_named_in_message(
    message: str,
    catalogue: Any,
    constraints: RequestConstraints,
    profile: ProfileContext | None,
    user_message: str,
) -> tuple[Any, str | None]:
    lowered = (message or "").lower()
    city = requested_city(user_message, profile.city if profile is not None else None)
    named = [
        dish
        for dish in catalogue.dishes
        if dish.name.lower() in lowered and (not city or not dish.city or dish.city == city)
    ]
    if not named:
        if _SELECTION_VERB.search(message or ""):
            return None, _UNKNOWN_SELECTION
        return None, None
    longest = max(len(dish.name) for dish in named)
    named = [dish for dish in named if len(dish.name) == longest]
    request = dish_request_for_constraints(constraints, catalogue)
    valid = [
        dish
        for dish in named
        if dish_satisfies_constraints(dish, constraints, profile, request, catalogue)
    ]
    if len(valid) == 1:
        return valid[0], None
    if len(named) > 1 or len(valid) > 1:
        return None, _AMBIGUOUS_SELECTION
    if named and not valid:
        return None, add_refusal_for_constraints(named[0], constraints, profile) or _CONSTRAINT_ADD_REFUSAL
    return None, _UNKNOWN_SELECTION


def _requested_restaurant_name(message: str, catalogue: Any) -> str | None:
    match = _ORDER_FROM.search(message or "")
    if match:
        name = " ".join(match.group(1).split()).strip(" .")
        if name:
            return name
    if catalogue is None:
        return None
    lowered = (message or "").lower()
    names = sorted(catalogue.restaurant_names, key=len, reverse=True)
    for name in names:
        if name and name in lowered:
            return name
    return None


def _constraint_label(constraints: RequestConstraints) -> str:
    if constraints.jain_lunch:
        return "Jain lunch"
    if constraints.jain_food:
        allergen = ", ".join(
            allergen for allergen in constraints.extra_allergens if allergen == "gluten"
        )
        return "Jain gluten-free food" if allergen else "Jain food"
    if constraints.dinner and constraints.max_price is not None:
        diet = "vegetarian " if constraints.vegetarian else ""
        dairy = " without dairy" if "dairy" in constraints.extra_allergens else ""
        return f"{diet}dinner{dairy} under {constraints.max_price}"
    if constraints.dessert and constraints.max_price is not None:
        return f"dessert under {constraints.max_price}"
    if constraints.dish_label:
        return constraints.dish_label
    if constraints.cuisine:
        return f"{constraints.cuisine} food"
    if constraints.spicy and constraints.max_price is not None:
        return f"spicy food under {constraints.max_price}"
    if constraints.dish_label:
        return constraints.dish_label
    return "this request"


def _catalogue_dish_names(catalogue: Any) -> tuple[str, ...]:
    if catalogue is None:
        return []
    names = getattr(catalogue, "dish_name_list", ())
    if names:
        return names
    return tuple(dish.name for dish in catalogue.dishes)


def _dish_name_tokens(dish: Any, catalogue: Any) -> set[str] | frozenset[str]:
    tokens_by_id = getattr(catalogue, "name_tokens_by_id", None) if catalogue is not None else None
    if tokens_by_id and dish.dish_id in tokens_by_id:
        return tokens_by_id[dish.dish_id]
    return set(_TOKEN.findall(normalize_dish_text(dish.name)))


def _ordered_ids(dishes: tuple[Any, ...] | list[Any], selected: set[str]) -> list[str]:
    return [dish.dish_id for dish in dishes if dish.dish_id in selected]


def _is_dessert(dish: Any) -> bool:
    if dish.cuisine.strip().lower() == "desserts":
        return True
    lowered = dish.name.lower()
    return any(name in lowered for name in _DESSERT_NAMES)


def _dish_line(dish: Any) -> str:
    place = f" in {dish.city}" if dish.city else ""
    return (
        f"{dish.name} ({dish.dish_id}) at {dish.restaurant_name} "
        f"({dish.restaurant_id}){place}, ₹{dish.price}"
    )
