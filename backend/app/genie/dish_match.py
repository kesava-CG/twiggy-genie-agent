"""Match catalogue dishes to the current user request."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from backend.app.genie.dish_aliases import ambiguous_alias, apply_dish_aliases
from backend.app.genie.language import has_romanized_telugu, has_telugu_script

_TOKEN = re.compile(r"[a-z0-9]+")
_SPACE = re.compile(r"\s+")
_RESTAURANT_DISCOVERY = re.compile(
    r"(?:\brestaurants?\b|రెస్టారెంట్లు|రెస్టారెంట్)",
    re.IGNORECASE,
)
_MENU_REQUEST = re.compile(
    r"(?:\bmenus?\b|మెనూ)",
    re.IGNORECASE,
)
_EXPLICIT_DISH_ASK = re.compile(
    r"(?:\b(?:please\s+order|order\s+(?:a|an|the)|find|want|need|get|show|bring|give|"
    r"kavali|kaavali|ivvandi|cheyandi|cheyyandi)\b|కావాలి|ఆర్డర్|చేయాలి|చేయండి)",
    re.IGNORECASE,
)
_RESTRICTION_PHRASE = re.compile(
    r"\b(?:no|without|allergic to|allergy to)\s+"
    r"(?:peanuts?|soy|dairy|gluten|shellfish|eggs?|tree nuts?)\b"
    r"|\bgluten[- ]free\b",
    re.IGNORECASE,
)
_DIET_WORDS = frozenset({"veg", "vegetarian"})
_SIZE_WORDS = frozenset({"combo", "large", "regular", "special", "coastal"})
_GENERIC_FOOD = frozenset({"something", "food", "dish", "meal", "anything", "option", "item", "items"})
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "please",
        "order",
        "find",
        "want",
        "get",
        "need",
        "show",
        "bring",
        "give",
        "can",
        "you",
        "me",
        "i",
        "my",
        "for",
        "in",
        "at",
        "to",
        "of",
        "on",
        "from",
        "with",
        "and",
        "or",
        "one",
        "some",
        "any",
        "there",
        "that",
        "this",
        "is",
        "are",
        "do",
        "does",
        "what",
        "which",
        "how",
        "much",
        "cost",
        "costs",
        "price",
        "available",
        "availability",
        "today",
        "now",
        "okay",
        "then",
        "yes",
        "no",
        "cart",
        "add",
        "buy",
        "have",
        "has",
        "would",
        "like",
        "could",
        "shall",
        "will",
        "just",
        "also",
        "very",
        "really",
        "restaurant",
        "restaurants",
        "menu",
        "menus",
        "city",
        "where",
        "track",
        "tracking",
        "status",
        "cancel",
        "preview",
        "quantity",
        "portion",
        "plate",
        "serve",
        "serves",
        "serving",
        "naku",
        "naaku",
        "kavali",
        "kaavali",
        "ivvandi",
        "cheyandi",
        "cheyyandi",
        "undi",
        "unnadi",
    }
)
_CITY_ALIASES = {
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
    "hyderabad": "Hyderabad",
    "chennai": "Chennai",
    "mumbai": "Mumbai",
    "delhi": "Delhi",
    "pune": "Pune",
}
_PROTECTED_MODIFIERS = frozenset(
    {
        "chicken",
        "mutton",
        "fish",
        "prawn",
        "paneer",
        "veg",
        "vegetarian",
        "vegan",
        "egg",
        "salad",
        "curry",
        "fry",
        "biryani",
    }
)
_ACCEPTED_VARIANT_EXTRAS = {
    frozenset({"chicken", "biryani"}): frozenset({"hyderabadi"}),
    frozenset({"hyderabadi", "chicken", "biryani"}): frozenset(),
    frozenset({"masala", "dosa"}): frozenset({"mysore"}),
}
_TELUGU_REPLACEMENTS = (
    ("శాకాహార", " veg "),
    ("బిర్యానీ", " biryani "),
    ("బిర్యాని", " biryani "),
)


@dataclass(frozen=True)
class DishRequest:
    """The dish the current user turn asked for."""

    label: str
    required_tokens: tuple[str, ...]
    head: str
    veg_only: bool = False
    category: bool = False
    clarify: bool = False


@lru_cache(maxsize=8192)
def normalize_dish_text(text: str) -> str:
    """Normalize case, punctuation, spacing and supported Telugu dish words."""
    cleaned = apply_dish_aliases(text if isinstance(text, str) else "")
    for source, replacement in _TELUGU_REPLACEMENTS:
        cleaned = cleaned.replace(source, replacement)
    cleaned = cleaned.lower().replace("-", " ")
    # Keep Telugu letters and combining marks so dish asks such as కావాలి survive.
    cleaned = re.sub(r"[^\w\s\u0C00-\u0C7F]", " ", cleaned, flags=re.UNICODE)
    return _SPACE.sub(" ", cleaned).strip()


def dish_request(
    message: str,
    dish_names: tuple[str, ...] | list[str] = (),
    restaurant_names: tuple[str, ...] | list[str] = (),
) -> DishRequest | None:
    """Return a dish, category, unknown-dish, or clarification request."""
    normalized = _without_restaurant_names(normalize_dish_text(message), restaurant_names)
    normalized = _RESTRICTION_PHRASE.sub(" ", normalized)
    normalized = _SPACE.sub(" ", normalized).strip()
    if not normalized:
        return None
    vocabulary = _vocabulary(dish_names)
    restaurant_tokens = _vocabulary(restaurant_names) - vocabulary
    tokens = [_canonical_token(token, vocabulary) for token in _TOKEN.findall(normalized)]
    veg_only = "veg" in tokens or "vegetarian" in tokens
    if "jain" in tokens and "lunch" in tokens:
        return DishRequest(
            label="jain lunch",
            required_tokens=(),
            head="lunch",
            veg_only=True,
            category=True,
        )
    dish_tokens = [
        token
        for token in tokens
        if token in vocabulary and token not in _DIET_WORDS and token not in _CITY_ALIASES
    ]
    dish_tokens = list(dict.fromkeys(dish_tokens))
    if ambiguous_alias(message) and len(dish_tokens) <= 1:
        return DishRequest(
            label="that dish",
            required_tokens=(),
            head="",
            veg_only=veg_only,
            clarify=True,
        )
    if dish_tokens:
        head = dish_tokens[-1]
        return DishRequest(
            label=" ".join(dish_tokens),
            required_tokens=tuple(dish_tokens),
            head=head,
            veg_only=veg_only,
            category=len(dish_tokens) == 1,
        )
    if _MENU_REQUEST.search(message or ""):
        return None
    if _RESTAURANT_DISCOVERY.search(message or ""):
        return None
    content = [
        token
        for token in tokens
        if token not in _STOPWORDS
        and token not in _CITY_ALIASES
        and token not in restaurant_tokens
        and token not in _DIET_WORDS
        and not token.isdigit()
        and token.isascii()
    ]
    content = list(dict.fromkeys(content))
    if re.search(r"\b(?:my order|the order|track|tracking|cancel)\b", normalized):
        return None
    telugu_turn = has_telugu_script(message or "") or has_romanized_telugu(message or "")
    if telugu_turn and (
        _EXPLICIT_DISH_ASK.search(message or "") or _EXPLICIT_DISH_ASK.search(normalized)
    ):
        return DishRequest(
            label="that dish",
            required_tokens=(),
            head="",
            veg_only=veg_only,
            clarify=True,
        )
    if not content or not _EXPLICIT_DISH_ASK.search(normalized):
        return None
    if all(token in _GENERIC_FOOD for token in content):
        return DishRequest(
            label="that dish",
            required_tokens=(),
            head="",
            veg_only=veg_only,
            clarify=True,
        )
    return DishRequest(
        label=" ".join(content),
        required_tokens=tuple(content),
        head=content[-1],
        veg_only=veg_only,
    )


def dish_matches(
    name: str,
    veg_type: str | None,
    request: DishRequest,
    extra_tokens: tuple[str, ...] = (),
) -> bool:
    """True only when every required dish token is present in the dish name."""
    if request.clarify:
        return False
    tokens = set(_TOKEN.findall(normalize_dish_text(name)))
    if request.veg_only and veg_type != "veg":
        return False
    required = [token for token in request.required_tokens if token not in _DIET_WORDS]
    required.extend(token for token in extra_tokens if token not in required)
    if not required or not all(token in tokens for token in required):
        return False
    if request.category:
        return True
    return classify_dish_match(name, veg_type, request, extra_tokens) in {"exact", "variant"}


def classify_dish_match(
    name: str,
    veg_type: str | None,
    request: DishRequest,
    extra_tokens: tuple[str, ...] = (),
) -> str:
    """Classify a catalogue name as exact, variant, related, or none."""
    if request.clarify:
        return "none"
    if request.veg_only and veg_type != "veg":
        return "none"
    required = [token for token in request.required_tokens if token not in _DIET_WORDS]
    required.extend(token for token in extra_tokens if token not in required)
    if not required:
        return "none"
    base_tokens = [
        token
        for token in _TOKEN.findall(normalize_dish_text(name))
        if token not in _SIZE_WORDS
    ]
    if not all(token in base_tokens for token in required):
        return "none"
    extras = [
        token
        for token in base_tokens
        if token not in required and token not in _DIET_WORDS
    ]
    if not extras:
        return "exact"
    accepted = _ACCEPTED_VARIANT_EXTRAS.get(frozenset(required), frozenset())
    if extras and all(token in accepted for token in extras):
        return "variant"
    if any(token in _PROTECTED_MODIFIERS or token not in accepted for token in extras):
        return "related"
    return "none"


def requested_city(message: str, profile_city: str | None = None) -> str | None:
    """Prefer a city named in the current turn, otherwise the saved profile city."""
    tokens = set(_TOKEN.findall(normalize_dish_text(message)))
    for alias, city in _CITY_ALIASES.items():
        if alias in tokens:
            return city
    if isinstance(profile_city, str) and profile_city.strip():
        return profile_city.strip()
    return None


def distinctive_tokens(
    message: str,
    dish_names: tuple[str, ...] | list[str],
    request: DishRequest,
    restaurant_names: tuple[str, ...] | list[str] = (),
) -> tuple[str, ...]:
    """Require query words that are part of real catalogue dish names."""
    vocabulary = _vocabulary(dish_names)
    restaurant_tokens = _vocabulary(restaurant_names) - vocabulary
    query = set(_TOKEN.findall(_without_restaurant_names(normalize_dish_text(message), restaurant_names)))
    ignored = (
        set(request.required_tokens)
        | _DIET_WORDS
        | set(_CITY_ALIASES)
        | restaurant_tokens
        | _STOPWORDS
    )
    return tuple(sorted(token for token in query & vocabulary if token not in ignored))


def match_rank(
    name: str,
    request: DishRequest,
    extra_tokens: tuple[str, ...] = (),
) -> tuple[int, int, str]:
    """Prefer closer catalogue names over longer variants."""
    normalized = normalize_dish_text(name)
    tokens = _TOKEN.findall(normalized)
    required = [token for token in request.required_tokens if token not in _DIET_WORDS]
    required.extend(token for token in extra_tokens if token not in required)
    label = " ".join(required)
    exact = 0 if normalized == label or normalized.startswith(f"{label} ") else 1
    return (exact, len(tokens), normalized)


def same_category(name: str, request: DishRequest) -> bool:
    if not request.head:
        return False
    normalized = normalize_dish_text(name)
    return request.head in normalized


def dish_allowed(
    *,
    diet: str | None,
    profile_allergens: tuple[str, ...] | list[str],
    veg_type: str | None,
    jain_friendly: bool,
    dish_allergens: tuple[str, ...] | list[str],
) -> bool:
    """Apply the existing diet and allergen rules to one catalogue dish."""
    if set(profile_allergens) & set(dish_allergens):
        return False
    if diet in {None, "nonveg"}:
        return True
    if diet == "veg":
        return veg_type == "veg"
    if diet == "eggetarian":
        return veg_type in {"veg", "egg"}
    if diet == "jain":
        return jain_friendly
    return False


def diet_blocks_request(diet: str | None, request: DishRequest) -> bool:
    blocked = {
        "veg": {"chicken", "mutton", "egg", "fish", "prawn", "crab"},
        "jain": {"chicken", "mutton", "egg", "fish", "prawn", "crab"},
        "eggetarian": {"chicken", "mutton", "fish", "prawn", "crab"},
    }
    forbidden = blocked.get(diet or "", set())
    return any(token in request.required_tokens for token in forbidden)


def is_menu_request(message: str) -> bool:
    return _MENU_REQUEST.search(message or "") is not None


@lru_cache(maxsize=32)
def _normalized_restaurant_names(restaurant_names: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(
        sorted(
            (normalize_dish_text(item) for item in restaurant_names),
            key=len,
            reverse=True,
        )
    )


def _without_restaurant_names(message: str, restaurant_names: tuple[str, ...] | list[str]) -> str:
    cleaned = message
    names = (
        restaurant_names
        if isinstance(restaurant_names, tuple)
        else tuple(restaurant_names)
    )
    for name in _normalized_restaurant_names(names):
        if name:
            cleaned = cleaned.replace(name, " ")
    return _SPACE.sub(" ", cleaned).strip()


def _canonical_token(token: str, vocabulary: set[str]) -> str:
    if token in vocabulary or not token.endswith("s"):
        return token
    singular = token[:-1]
    if singular in vocabulary:
        return singular
    if token.endswith("es") and token[:-2] in vocabulary:
        return token[:-2]
    return token


@lru_cache(maxsize=16)
def _vocabulary_cached(names: tuple[str, ...]) -> frozenset[str]:
    vocabulary: set[str] = set()
    for name in names:
        vocabulary.update(_TOKEN.findall(normalize_dish_text(name)))
    return frozenset(vocabulary - _SIZE_WORDS)


def _vocabulary(names: tuple[str, ...] | list[str]) -> set[str]:
    key = names if isinstance(names, tuple) else tuple(names)
    return set(_vocabulary_cached(key))
