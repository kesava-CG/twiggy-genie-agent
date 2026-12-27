"""Authenticated profile facts used to personalize Genie replies."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.types import ASGIApp

from backend.app.deps import get_db
from backend.app.models import Profile, Restaurant


@dataclass(frozen=True)
class ProfileContext:
    display_name: str | None
    diet: str | None
    city: str | None
    address: str | None
    budget: int | None
    allergens: tuple[str, ...] = ()


def normalize_spoken_name(display_name: str | None) -> str | None:
    if not isinstance(display_name, str):
        return None
    cleaned = " ".join(display_name.split())
    return cleaned or None


def load_profile_context(app: ASGIApp | None, user_id: str) -> ProfileContext:
    if app is None:
        return ProfileContext(None, None, None, None, None)
    try:
        with _session(app) as session:
            profile = session.get(Profile, user_id)
            if profile is None:
                return ProfileContext(None, None, None, None, None)
            allergens = tuple(
                item for item in (profile.allergens or []) if isinstance(item, str) and item
            )
            return ProfileContext(
                display_name=normalize_spoken_name(profile.display_name),
                diet=profile.diet,
                city=profile.city,
                address=profile.address,
                budget=profile.budget,
                allergens=allergens,
            )
    except (SQLAlchemyError, RuntimeError, StopIteration):
        return ProfileContext(None, None, None, None, None)


def restaurant_name(app: ASGIApp | None, restaurant_id: object) -> str | None:
    if app is None or not isinstance(restaurant_id, str) or not restaurant_id:
        return None
    try:
        with _session(app) as session:
            restaurant = session.get(Restaurant, restaurant_id)
            return restaurant.name if restaurant is not None else None
    except (SQLAlchemyError, RuntimeError, StopIteration):
        return None


def conversational_instruction(
    profile: ProfileContext,
    *,
    language_code: str | None = None,
    reply_style: str | None = None,
) -> str:
    name = profile.display_name
    address_line = (
        f"The saved delivery address is {profile.address}."
        if profile.address
        else "The profile has no saved delivery address."
    )
    identity = (
        f"Address the signed-in user as {name}. "
        f"Write the name exactly as {name}. Do not translate or transliterate the name."
        if name
        else "The signed-in user has no saved name. Do not invent a name."
    )
    language = language_code if language_code in {"en-IN", "te-IN"} else "en-IN"
    style = reply_style if reply_style in {"english", "telugu", "mixed"} else (
        "telugu" if language == "te-IN" else "english"
    )
    if style == "mixed":
        language_line = (
            "The latest user turn is Telugu-English mixed. Reply with a natural "
            "Telugu-English code-mixed response. Use Telugu script for Telugu words "
            "and keep English food names, restaurant names, and the registered display "
            "name unchanged. Do not translate every technical or restaurant term. "
            "Do not answer this mixed turn only in English. "
            "Spoken and displayed replies must communicate the same information."
        )
    elif language == "te-IN" or style == "telugu":
        language_line = (
            "The latest user turn is Telugu. Reply in Telugu, preferably using Telugu script. "
            "Keep English food names and the registered display name unchanged. "
            "Do not answer a clear Telugu query in English. "
            "Do not default to English because English is easier to generate. "
            "Spoken and displayed replies must communicate the same information."
        )
    else:
        language_line = (
            "The latest user turn is English. Reply in English. "
            "Do not continue a previous Telugu reply language. "
            "Spoken and displayed replies must communicate the same information."
        )
    language_line = (
        f"{language_line} Reply in the language used by the user in the current turn. "
        "Switch response language immediately when the user changes languages. "
        "Do not let the previous assistant response determine the language of the next response. "
        "Never default to English simply because the model is more comfortable generating English."
    )
    city_line = f"The profile city is {profile.city}." if profile.city else ""
    diet_line = f"The profile diet is {profile.diet}." if profile.diet else ""
    return " ".join(
        part
        for part in (
            identity,
            city_line,
            diet_line,
            address_line,
            language_line,
            "Help the user order food through natural conversation.",
            "Ask a clarifying question when the dish, quantity, restaurant, or other needed detail is missing.",
            "Remember answers already given in this conversation and do not ask them again.",
            "Search restaurants and menus only through the provided tools.",
            "A restaurant name is not a dish match. Finding a restaurant does not make every menu item relevant.",
            "Recommend only dishes that match the requested dish. Do not substitute desserts or unrelated items.",
            "If the requested dish is unavailable or blocked by the saved diet, say so and do not invent alternatives.",
            "Use actual tool results for restaurant names, dish names, availability, and prices.",
            "Never invent a price, restaurant, dish, address, or total.",
            "If a requested dish is unavailable, suggest only relevant alternatives from the same category.",
            "Do not substitute another restaurant when the requested restaurant is missing.",
            "A generic continuation does not authorize a restaurant change or an order.",
            "Cuisine requests must stay within that cuisine and the saved allergen rules.",
            "Allow the user to inspect or change the cart, quantity, or dish.",
            "Order tracking and cancellation use the provided tools.",
            "You cannot place an order yourself.",
            "After a preview, ask the user to reply yes in English, or no.",
            "If the current turn is Telugu or mixed, explain in Telugu that the user must say the exact English word yes to confirm the order.",
            "Do not treat a question, silence, or casual acknowledgement as approval.",
        )
        if part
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
