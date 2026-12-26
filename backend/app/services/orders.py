"""Preview, placement, tracking and cancellation."""

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.errors import CommerceError
from backend.app.models import (
    CartItem,
    Dish,
    Order,
    OrderConfirmation,
    OrderItem,
    Profile,
    Restaurant,
    User,
)
from backend.app.schemas.commerce import (
    CartLine,
    OrderItemResponse,
    OrderResponse,
    PreviewResponse,
)
from backend.app.services.cart import clear_cart, lock_cart
from backend.app.services.eta import delivery_eta_minutes, distance_km
from backend.app.services.guardrails import assert_dish_allowed, needs_reconfirmation
from backend.app.services.location import profile_point

CANCEL_BLOCKED = {"OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"}


def _now() -> datetime:
    return datetime.now(UTC)


def _cart_snapshot(session: Session, cart_id: str) -> tuple[str, list[CartLine], int, int]:
    items = list(session.scalars(select(CartItem).where(CartItem.cart_id == cart_id)))
    if not items:
        raise CommerceError(409, "Cart is empty")
    lines: list[CartLine] = []
    restaurant_id = None
    total = 0
    slowest = 0
    for item in items:
        dish = session.get(Dish, item.dish_id)
        if dish is None:
            raise CommerceError(409, "Cart contains an unknown dish")
        if restaurant_id is None:
            restaurant_id = dish.restaurant_id
        elif dish.restaurant_id != restaurant_id:
            raise CommerceError(409, "Cart contains dishes from more than one restaurant")
        slowest = max(slowest, dish.prep_minutes)
        line_total = dish.price * item.quantity
        total += line_total
        lines.append(
            CartLine(
                dish_id=dish.id,
                name=dish.name,
                quantity=item.quantity,
                unit_price=dish.price,
                line_total=line_total,
            )
        )
    lines.sort(key=lambda line: line.dish_id)
    assert restaurant_id is not None
    return restaurant_id, lines, total, slowest


def cart_fingerprint(
    *,
    user_id: str,
    cart_id: str,
    restaurant_id: str,
    address: str | None,
    lat: float,
    lng: float,
    kind: str,
    lines: list[CartLine],
    total: int,
) -> str:
    payload = {
        "user_id": user_id,
        "cart_id": cart_id,
        "restaurant_id": restaurant_id,
        "address": address,
        "lat": lat,
        "lng": lng,
        "kind": kind,
        "total": total,
        "items": [
            {
                "dish_id": line.dish_id,
                "quantity": line.quantity,
                "unit_price": line.unit_price,
                "line_total": line.line_total,
            }
            for line in lines
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _validate_cart(session: Session, user: User, cart_id: str) -> tuple[Profile, str, list[CartLine], int, int]:
    profile = session.get(Profile, user.id)
    if profile is None:
        raise CommerceError(404, "Profile not found")
    restaurant_id, lines, total, slowest = _cart_snapshot(session, cart_id)
    restaurant = session.get(Restaurant, restaurant_id)
    if restaurant is None or not restaurant.is_open:
        raise CommerceError(409, "Restaurant is closed")
    for line in lines:
        dish = session.get(Dish, line.dish_id)
        if dish is None:
            raise CommerceError(409, "Cart contains an unknown dish")
        assert_dish_allowed(profile, dish)
    return profile, restaurant_id, lines, total, slowest


def preview_order(session: Session, user: User, reconfirm: bool) -> PreviewResponse:
    cart = lock_cart(session, user.id)
    profile, restaurant_id, lines, total, slowest = _validate_cart(session, user, cart.id)
    restaurant = session.get(Restaurant, restaurant_id)
    assert restaurant is not None
    origin = profile_point(session, profile)
    eta = delivery_eta_minutes(
        slowest,
        distance_km(origin[0], origin[1], restaurant.lat, restaurant.lng),
    )
    required = needs_reconfirmation(total, profile.budget)
    if required and not reconfirm:
        return PreviewResponse(
            confirmation_id=None,
            kind=None,
            total=total,
            requires_reconfirmation=True,
            restaurant_id=restaurant_id,
            eta_minutes=eta,
            items=lines,
        )
    kind = "reconfirm" if required else "standard"
    fingerprint = cart_fingerprint(
        user_id=user.id,
        cart_id=cart.id,
        restaurant_id=restaurant_id,
        address=profile.address,
        lat=origin[0],
        lng=origin[1],
        kind=kind,
        lines=lines,
        total=total,
    )
    confirmation = OrderConfirmation(
        id=str(uuid.uuid4()),
        user_id=user.id,
        cart_id=cart.id,
        kind=kind,
        cart_fingerprint=fingerprint,
        total=total,
        expires_at=_now() + timedelta(minutes=get_settings().confirmation_ttl_minutes),
    )
    session.add(confirmation)
    session.flush()
    return PreviewResponse(
        confirmation_id=confirmation.id,
        kind=kind,
        total=total,
        requires_reconfirmation=False,
        restaurant_id=restaurant_id,
        eta_minutes=eta,
        items=lines,
    )


def place_order(session: Session, user: User, confirmation_id: str) -> OrderResponse:
    cart = lock_cart(session, user.id)
    confirmation = session.scalar(
        select(OrderConfirmation)
        .where(OrderConfirmation.id == confirmation_id)
        .with_for_update()
    )
    if confirmation is None or confirmation.user_id != user.id or confirmation.cart_id != cart.id:
        raise CommerceError(404, "Confirmation not found")
    if confirmation.used_at is not None:
        raise CommerceError(409, "Confirmation has already been used")
    if confirmation.expires_at <= _now():
        raise CommerceError(409, "Confirmation has expired")
    profile, restaurant_id, lines, total, _slowest = _validate_cart(session, user, cart.id)
    if needs_reconfirmation(total, profile.budget) and confirmation.kind != "reconfirm":
        raise CommerceError(409, "Order requires a second confirmation")
    origin = profile_point(session, profile)
    fingerprint = cart_fingerprint(
        user_id=user.id,
        cart_id=cart.id,
        restaurant_id=restaurant_id,
        address=profile.address,
        lat=origin[0],
        lng=origin[1],
        kind=confirmation.kind,
        lines=lines,
        total=total,
    )
    if fingerprint != confirmation.cart_fingerprint or total != confirmation.total:
        raise CommerceError(409, "Cart changed after preview")
    order = Order(
        id=str(uuid.uuid4()),
        user_id=user.id,
        restaurant_id=restaurant_id,
        confirmation_id=confirmation.id,
        status="PLACED",
        total=total,
        placed_at=_now(),
        address=profile.address,
    )
    session.add(order)
    try:
        session.flush()
    except IntegrityError as exc:
        raise CommerceError(409, "Confirmation has already been used") from exc
    for line in lines:
        session.add(
            OrderItem(
                order_id=order.id,
                dish_id=line.dish_id,
                dish_name=line.name,
                unit_price=line.unit_price,
                quantity=line.quantity,
            )
        )
    confirmation.used_at = _now()
    clear_cart(session, cart)
    session.flush()
    return track_order(session, user, order.id)


def _eta_for_order(session: Session, order: Order, profile: Profile) -> int:
    restaurant = session.get(Restaurant, order.restaurant_id)
    items = list(session.scalars(select(OrderItem).where(OrderItem.order_id == order.id)))
    slowest = 0
    for item in items:
        dish = session.get(Dish, item.dish_id)
        if dish is not None:
            slowest = max(slowest, dish.prep_minutes)
    if restaurant is None:
        return slowest
    origin = profile_point(session, profile)
    return delivery_eta_minutes(
        slowest,
        distance_km(origin[0], origin[1], restaurant.lat, restaurant.lng),
    )


def derived_status(placed_at: datetime, eta_minutes: int, now: datetime) -> str:
    elapsed = (now - placed_at).total_seconds() / 60
    delivered_at = max(eta_minutes, 11)
    if elapsed >= delivered_at:
        return "DELIVERED"
    if elapsed >= 10:
        return "OUT_FOR_DELIVERY"
    if elapsed >= 5:
        return "PREPARING"
    if elapsed >= 2:
        return "ACCEPTED"
    return "PLACED"


def _owned_order(session: Session, user: User, order_id: str) -> Order:
    order = session.scalar(select(Order).where(Order.id == order_id, Order.user_id == user.id))
    if order is None:
        raise CommerceError(404, "Order not found")
    return order


def list_orders(session: Session, user: User) -> list[OrderResponse]:
    order_ids = list(
        session.scalars(
            select(Order.id)
            .where(Order.user_id == user.id)
            .order_by(Order.placed_at.desc(), Order.id.desc())
        )
    )
    return [track_order(session, user, order_id) for order_id in order_ids]


def track_order(session: Session, user: User, order_id: str) -> OrderResponse:
    order = _owned_order(session, user, order_id)
    profile = session.get(Profile, user.id)
    if profile is None:
        raise CommerceError(404, "Profile not found")
    eta = _eta_for_order(session, order, profile)
    if order.status != "CANCELLED":
        order.status = derived_status(order.placed_at, eta, _now())
        session.flush()
    items = list(session.scalars(select(OrderItem).where(OrderItem.order_id == order.id)))
    return OrderResponse(
        id=order.id,
        restaurant_id=order.restaurant_id,
        status=order.status,
        total=order.total,
        address=order.address,
        eta_minutes=eta,
        items=[
            OrderItemResponse(
                dish_id=item.dish_id,
                dish_name=item.dish_name,
                unit_price=item.unit_price,
                quantity=item.quantity,
            )
            for item in items
        ],
    )


def cancel_order(session: Session, user: User, order_id: str) -> OrderResponse:
    order = _owned_order(session, user, order_id)
    current = track_order(session, user, order_id)
    if current.status in CANCEL_BLOCKED:
        raise CommerceError(409, "Order can no longer be cancelled")
    order.status = "CANCELLED"
    session.flush()
    return track_order(session, user, order_id)
