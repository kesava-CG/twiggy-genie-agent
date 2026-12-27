"""Agent-level checks that run before Genie mutates a cart or places an order."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.types import ASGIApp

from backend.app.deps import get_db
from backend.app.errors import CommerceError
from backend.app.mcp_server.commerce import CommerceApiError, CommerceClient
from backend.app.models import Cart, CartItem
from backend.app.services.catalogue import (
    ResolvedDish,
    dish_belongs_to_restaurant,
    resolve_dish,
)
from backend.app.services.guardrails import assert_dish_allowed, needs_reconfirmation

_DIET_REFUSAL = (
    "I cannot add that dish because it conflicts with your dietary or allergen restrictions."
)
_CLOSED_REFUSAL = "I cannot order from a closed restaurant."
_UNKNOWN_DISH = "I cannot add that dish because it could not be verified."
_MISMATCH = "I cannot add that dish because it does not belong to its restaurant."
_PLACE_REFUSAL = (
    "I cannot place this order until the cart, restaurant and confirmation checks pass."
)
_BUDGET_REFUSAL = "This total needs a second confirmation before the order can be placed."


class AgentGuardrails:
    """Re-check Commerce facts with the signed-in user's token before side effects."""

    def __init__(self, app: ASGIApp | None) -> None:
        self._app = app
        self._commerce = CommerceClient(app) if isinstance(app, FastAPI) else None

    async def refuse_add(
        self,
        token: str,
        dish_id: str,
        *,
        expected_restaurant_id: str | None = None,
    ) -> str | None:
        """Return a refusal when the dish must not be added. None means Commerce may proceed."""
        if self._commerce is None:
            return _UNKNOWN_DISH
        try:
            profile = await self._commerce.request("GET", "/api/profile", token)
            resolved = self._resolve(dish_id)
        except CommerceApiError:
            return _UNKNOWN_DISH
        if resolved is None:
            return _UNKNOWN_DISH
        if expected_restaurant_id is not None and not dish_belongs_to_restaurant(
            resolved,
            expected_restaurant_id,
        ):
            return _MISMATCH
        if not resolved.restaurant_open:
            return _CLOSED_REFUSAL
        try:
            assert_dish_allowed(_profile_view(profile), _dish_view(resolved))
        except CommerceError:
            return _DIET_REFUSAL
        return None

    async def refuse_place(self, token: str, last_preview: dict[str, Any] | None) -> str | None:
        """Revalidate cart, restaurant, diet, allergens and budget before placement."""
        if self._commerce is None:
            return _PLACE_REFUSAL
        try:
            profile = await self._commerce.request("GET", "/api/profile", token)
            cart = await self._commerce.request("GET", "/api/cart", token)
        except CommerceApiError:
            return _PLACE_REFUSAL
        items = cart.get("items") if isinstance(cart, dict) else None
        restaurant_id = cart.get("restaurant_id") if isinstance(cart, dict) else None
        if not items or not isinstance(restaurant_id, str):
            return _PLACE_REFUSAL
        profile_view = _profile_view(profile)
        restaurant_open: bool | None = None
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("dish_id"), str):
                return _PLACE_REFUSAL
            resolved = self._resolve(item["dish_id"])
            if resolved is None or not dish_belongs_to_restaurant(resolved, restaurant_id):
                return _PLACE_REFUSAL
            if restaurant_open is None:
                restaurant_open = resolved.restaurant_open
            if not resolved.restaurant_open:
                return _CLOSED_REFUSAL
            try:
                assert_dish_allowed(profile_view, _dish_view(resolved))
            except CommerceError:
                return _DIET_REFUSAL
        if restaurant_open is not True:
            return _CLOSED_REFUSAL
        total = cart.get("total")
        budget = profile.get("budget") if isinstance(profile, dict) else None
        if not isinstance(total, int):
            return _PLACE_REFUSAL
        if needs_reconfirmation(total, budget if isinstance(budget, int) else None):
            preview = last_preview or {}
            if preview.get("server_reconfirmed") is not True:
                return _BUDGET_REFUSAL
        return None

    def cart_dish_ids(self, user_id: str) -> list[str]:
        """Return dish identifiers currently owned by the signed-in user's cart."""
        try:
            with self._session() as session:
                cart = session.scalar(select(Cart).where(Cart.user_id == user_id))
                if cart is None:
                    return []
                return list(
                    session.scalars(select(CartItem.dish_id).where(CartItem.cart_id == cart.id))
                )
        except (SQLAlchemyError, RuntimeError, StopIteration):
            return []

    def _resolve(self, dish_id: str) -> ResolvedDish | None:
        try:
            with self._session() as session:
                return resolve_dish(session, dish_id)
        except (SQLAlchemyError, RuntimeError, StopIteration):
            return None

    @contextmanager
    def _session(self) -> Iterator[Session]:
        if self._app is None:
            raise RuntimeError("Commerce database is unavailable")
        overrides = getattr(self._app, "dependency_overrides", {})
        provider = overrides.get(get_db, get_db)
        generator = provider()
        session = next(generator)
        try:
            yield session
        finally:
            generator.close()


def _profile_view(profile: Any) -> SimpleNamespace:
    data = profile if isinstance(profile, dict) else {}
    allergens = data.get("allergens")
    return SimpleNamespace(
        diet=data.get("diet"),
        allergens=list(allergens) if isinstance(allergens, list) else [],
    )


def _dish_view(dish: ResolvedDish) -> SimpleNamespace:
    return SimpleNamespace(
        id=dish.id,
        veg_type=dish.veg_type,
        jain_friendly=dish.jain_friendly,
        allergens=list(dish.allergens),
    )
