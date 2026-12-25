"""Personal cart operations. A cart belongs to one user and one restaurant."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.app.errors import CommerceError
from backend.app.models import Cart, CartItem, Dish, Profile, Restaurant, User
from backend.app.schemas.commerce import CartLine, CartResponse
from backend.app.services.guardrails import assert_dish_allowed

MAX_LINE_QUANTITY = 20


def get_or_create_cart(session: Session, user_id: str) -> Cart:
    cart = session.scalar(select(Cart).where(Cart.user_id == user_id))
    if cart is not None:
        return cart
    session.execute(
        insert(Cart)
        .values(id=str(uuid.uuid4()), user_id=user_id)
        .on_conflict_do_nothing(index_elements=["user_id"])
    )
    session.flush()
    cart = session.scalar(select(Cart).where(Cart.user_id == user_id))
    if cart is None:
        raise CommerceError(409, "Cart could not be created")
    return cart


def lock_cart(session: Session, user_id: str) -> Cart:
    get_or_create_cart(session, user_id)
    cart = session.scalar(select(Cart).where(Cart.user_id == user_id).with_for_update())
    if cart is None:
        raise CommerceError(404, "Cart not found")
    return cart


def _lines(session: Session, cart: Cart) -> tuple[str | None, list[CartLine], int]:
    items = list(session.scalars(select(CartItem).where(CartItem.cart_id == cart.id)))
    lines: list[CartLine] = []
    restaurant_id = None
    total = 0
    for item in items:
        dish = session.get(Dish, item.dish_id)
        if dish is None:
            raise CommerceError(409, "Cart contains an unknown dish")
        restaurant_id = dish.restaurant_id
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
    return restaurant_id, lines, total


def view_cart(session: Session, user: User) -> CartResponse:
    cart = get_or_create_cart(session, user.id)
    restaurant_id, lines, total = _lines(session, cart)
    return CartResponse(restaurant_id=restaurant_id, items=lines, total=total)


def _touch(cart: Cart) -> None:
    cart.updated_at = datetime.now(UTC)


def _require_orderable_dish(session: Session, user: User, dish_id: str) -> Dish:
    profile = session.get(Profile, user.id)
    dish = session.get(Dish, dish_id)
    if profile is None or dish is None:
        raise CommerceError(404, "Dish not found")
    restaurant = session.get(Restaurant, dish.restaurant_id)
    if restaurant is None or not restaurant.is_open:
        raise CommerceError(409, "Restaurant is closed")
    assert_dish_allowed(profile, dish)
    return dish


def _reject_quantity(quantity: int) -> None:
    if quantity < 1 or quantity > MAX_LINE_QUANTITY:
        raise CommerceError(409, "Cart line quantity must be between 1 and 20")


def add_item(session: Session, user: User, dish_id: str, quantity: int) -> CartResponse:
    dish = _require_orderable_dish(session, user, dish_id)
    _reject_quantity(quantity)
    cart = lock_cart(session, user.id)
    current_restaurant, _, _ = _lines(session, cart)
    if current_restaurant is not None and current_restaurant != dish.restaurant_id:
        raise CommerceError(409, "Cart already contains dishes from another restaurant")
    item = session.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish.id)
    )
    new_quantity = quantity if item is None else item.quantity + quantity
    if new_quantity > MAX_LINE_QUANTITY:
        raise CommerceError(409, "Cart line quantity cannot exceed 20")
    if item is None:
        session.add(CartItem(cart_id=cart.id, dish_id=dish.id, quantity=quantity))
    else:
        item.quantity = new_quantity
    _touch(cart)
    session.flush()
    return view_cart(session, user)


def set_quantity(session: Session, user: User, dish_id: str, quantity: int) -> CartResponse:
    dish = _require_orderable_dish(session, user, dish_id)
    _reject_quantity(quantity)
    cart = lock_cart(session, user.id)
    item = session.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish.id)
    )
    if item is None:
        raise CommerceError(404, "Dish is not in the cart")
    item.quantity = quantity
    _touch(cart)
    session.flush()
    return view_cart(session, user)


def remove_item(session: Session, user: User, dish_id: str) -> CartResponse:
    cart = lock_cart(session, user.id)
    item = session.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish_id)
    )
    if item is None:
        raise CommerceError(404, "Dish is not in the cart")
    session.delete(item)
    _touch(cart)
    session.flush()
    return view_cart(session, user)


def clear_cart(session: Session, cart: Cart) -> None:
    for item in session.scalars(select(CartItem).where(CartItem.cart_id == cart.id)):
        session.delete(item)
    _touch(cart)
    session.flush()
