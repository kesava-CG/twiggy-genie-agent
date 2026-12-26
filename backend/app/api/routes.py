"""HTTP routes for authentication, catalogue, carts and orders."""

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from backend.app.deps import get_current_user, get_db
from backend.app.genie.service import (
    invalidate_confirmations_after_cart_change,
    record_checkout_placement,
)
from backend.app.models import User
from backend.app.schemas.commerce import (
    CartItemQuantity,
    CartItemWrite,
    CartResponse,
    DishResponse,
    EvalTokenRequest,
    LoginRequest,
    OrderResponse,
    PlaceOrderRequest,
    PreviewRequest,
    PreviewResponse,
    ProfileResponse,
    ProfileUpdate,
    RegisterRequest,
    RestaurantResponse,
    TokenResponse,
)
from backend.app.services import auth, cart, catalogue, orders

router = APIRouter()


@router.post("/api/auth/register", response_model=TokenResponse)
def register(body: RegisterRequest, session: Session = Depends(get_db)) -> TokenResponse:
    return TokenResponse(token=auth.register_user(session, body))


@router.post("/api/auth/login", response_model=TokenResponse)
def login(body: LoginRequest, session: Session = Depends(get_db)) -> TokenResponse:
    return TokenResponse(token=auth.login_user(session, body))


@router.post("/api/eval/token", response_model=TokenResponse)
def eval_token(body: EvalTokenRequest, session: Session = Depends(get_db)) -> TokenResponse:
    return TokenResponse(token=auth.create_eval_user(session, body))


@router.get("/api/profile", response_model=ProfileResponse)
def read_profile(
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> ProfileResponse:
    return auth.get_profile(session, user)


@router.put("/api/profile", response_model=ProfileResponse)
def write_profile(
    body: ProfileUpdate,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> ProfileResponse:
    return auth.update_profile(session, user, body)


@router.get("/api/restaurants", response_model=list[RestaurantResponse])
def restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    veg: bool | None = None,
    min_rating: float | None = Query(default=None, ge=0, le=5),
    max_price: int | None = Query(default=None, ge=0),
    max_price_band: int | None = Query(default=None, ge=1, le=4),
    max_eta_minutes: int | None = Query(default=None, ge=0),
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> list[RestaurantResponse]:
    return catalogue.search_restaurants(
        session,
        user,
        city=city,
        cuisine=cuisine,
        veg=veg,
        min_rating=min_rating,
        max_price=max_price,
        max_price_band=max_price_band,
        max_eta_minutes=max_eta_minutes,
    )


@router.get("/api/restaurants/{restaurant_id}", response_model=RestaurantResponse)
def restaurant(
    restaurant_id: str,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> RestaurantResponse:
    return catalogue.get_restaurant(session, user, restaurant_id)


@router.get("/api/restaurants/{restaurant_id}/menu", response_model=list[DishResponse])
def menu(
    restaurant_id: str,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> list[DishResponse]:
    del user
    return catalogue.get_menu(session, restaurant_id)


@router.get("/api/cart", response_model=CartResponse)
def read_cart(
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> CartResponse:
    return cart.view_cart(session, user)


@router.post("/api/cart/items", response_model=CartResponse)
def add_cart_item(
    body: CartItemWrite,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> CartResponse:
    result = cart.add_item(session, user, body.dish_id, body.quantity)
    invalidate_confirmations_after_cart_change(request, user.id)
    return result


@router.patch("/api/cart/items/{dish_id}", response_model=CartResponse)
def update_cart_item(
    dish_id: str,
    body: CartItemQuantity,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> CartResponse:
    result = cart.set_quantity(session, user, dish_id, body.quantity)
    invalidate_confirmations_after_cart_change(request, user.id)
    return result


@router.delete("/api/cart/items/{dish_id}", response_model=CartResponse)
def delete_cart_item(
    dish_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> CartResponse:
    result = cart.remove_item(session, user, dish_id)
    invalidate_confirmations_after_cart_change(request, user.id)
    return result


@router.post("/api/orders/preview", response_model=PreviewResponse)
def preview(
    body: PreviewRequest,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> PreviewResponse:
    return orders.preview_order(session, user, body.reconfirm)


@router.post("/api/orders", response_model=OrderResponse)
def place(
    body: PlaceOrderRequest,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> OrderResponse:
    order = orders.place_order(session, user, body.confirmation_id)
    record_checkout_placement(request, user.id, body.confirmation_id, order.id)
    return order


@router.get("/api/orders", response_model=list[OrderResponse])
def list_owned_orders(
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> list[OrderResponse]:
    return orders.list_orders(session, user)


@router.get("/api/orders/{order_id}", response_model=OrderResponse)
def track(
    order_id: str,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> OrderResponse:
    return orders.track_order(session, user, order_id)


@router.post("/api/orders/{order_id}/cancel", response_model=OrderResponse)
def cancel(
    order_id: str,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> OrderResponse:
    return orders.cancel_order(session, user, order_id)
