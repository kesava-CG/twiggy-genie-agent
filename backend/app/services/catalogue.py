"""Restaurant search and menus. Descriptions are not returned.

Search ETA uses the slowest dish that matches the active filters.
Restaurant-detail ETA uses the slowest dish on the full menu.
The menu itself is the full catalogue for that restaurant, including
diet and allergen fields. Cart and order rules enforce the profile.
"""

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.errors import CommerceError
from backend.app.models import Dish, Profile, Restaurant, User
from backend.app.schemas.commerce import DishResponse, RestaurantResponse
from backend.app.services.eta import delivery_eta_minutes, distance_km
from backend.app.services.guardrails import dish_allowed_for_diet
from backend.app.services.location import profile_point


def _restaurant_eta(
    restaurant: Restaurant,
    dishes: list[Dish],
    origin: tuple[float, float],
) -> int:
    slowest = max((dish.prep_minutes for dish in dishes), default=0)
    distance = distance_km(origin[0], origin[1], restaurant.lat, restaurant.lng)
    return delivery_eta_minutes(slowest, distance)


def search_restaurants(
    session: Session,
    user: User,
    *,
    city: str | None,
    cuisine: str | None,
    veg: bool | None,
    min_rating: float | None,
    max_price: int | None,
    max_price_band: int | None,
    max_eta_minutes: int | None,
) -> list[RestaurantResponse]:
    profile = session.get(Profile, user.id)
    if profile is None:
        raise CommerceError(404, "Profile not found")
    origin = profile_point(session, profile)
    query = select(Restaurant)
    query = query.where(Restaurant.city == (city or profile.city))
    if cuisine:
        query = query.where(func.lower(Restaurant.cuisine) == cuisine.strip().lower())
    if min_rating is not None:
        query = query.where(Restaurant.rating >= min_rating)
    if max_price_band is not None:
        query = query.where(Restaurant.price_band <= max_price_band)
    restaurants = list(session.scalars(query.order_by(Restaurant.id)))
    results: list[RestaurantResponse] = []
    for restaurant in restaurants:
        dishes = list(session.scalars(select(Dish).where(Dish.restaurant_id == restaurant.id)))
        matching = dishes
        if veg:
            matching = [dish for dish in matching if dish.veg_type == "veg"]
        if max_price is not None:
            matching = [dish for dish in matching if dish.price <= max_price]
        matching = [dish for dish in matching if dish_allowed_for_diet(profile.diet, dish)]
        matching = [dish for dish in matching if not (set(profile.allergens) & set(dish.allergens))]
        if not matching:
            continue
        eta = _restaurant_eta(restaurant, matching, origin)
        if max_eta_minutes is not None and eta > max_eta_minutes:
            continue
        results.append(
            RestaurantResponse(
                id=restaurant.id,
                name=restaurant.name,
                city=restaurant.city,
                cuisine=restaurant.cuisine,
                lat=restaurant.lat,
                lng=restaurant.lng,
                rating=restaurant.rating,
                open_hours=restaurant.open_hours,
                is_open=restaurant.is_open,
                price_band=restaurant.price_band,
                eta_minutes=eta,
            )
        )
    return results


def get_restaurant(session: Session, user: User, restaurant_id: str) -> RestaurantResponse:
    profile = session.get(Profile, user.id)
    restaurant = session.get(Restaurant, restaurant_id)
    if profile is None or restaurant is None:
        raise CommerceError(404, "Restaurant not found")
    dishes = list(session.scalars(select(Dish).where(Dish.restaurant_id == restaurant.id)))
    eta = _restaurant_eta(restaurant, dishes, profile_point(session, profile))
    return RestaurantResponse(
        id=restaurant.id,
        name=restaurant.name,
        city=restaurant.city,
        cuisine=restaurant.cuisine,
        lat=restaurant.lat,
        lng=restaurant.lng,
        rating=restaurant.rating,
        open_hours=restaurant.open_hours,
        is_open=restaurant.is_open,
        price_band=restaurant.price_band,
        eta_minutes=eta,
    )


@dataclass(frozen=True)
class ResolvedDish:
    """One catalogue dish and the restaurant that owns it."""

    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    allergens: tuple[str, ...]
    restaurant_open: bool


def resolve_dish(session: Session, dish_id: str) -> ResolvedDish | None:
    """Load a dish by its identifier and verify the owning restaurant exists."""
    dish = session.get(Dish, dish_id)
    if dish is None:
        return None
    restaurant = session.get(Restaurant, dish.restaurant_id)
    if restaurant is None or restaurant.id != dish.restaurant_id:
        return None
    return ResolvedDish(
        id=dish.id,
        restaurant_id=dish.restaurant_id,
        name=dish.name,
        veg_type=dish.veg_type,
        jain_friendly=dish.jain_friendly,
        allergens=tuple(dish.allergens),
        restaurant_open=restaurant.is_open,
    )


def dish_belongs_to_restaurant(resolved: ResolvedDish, restaurant_id: str) -> bool:
    return resolved.restaurant_id == restaurant_id


def get_menu(session: Session, restaurant_id: str) -> list[DishResponse]:
    restaurant = session.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise CommerceError(404, "Restaurant not found")
    dishes = session.scalars(
        select(Dish).where(Dish.restaurant_id == restaurant_id).order_by(Dish.id)
    )
    return [
        DishResponse(
            id=dish.id,
            restaurant_id=dish.restaurant_id,
            name=dish.name,
            veg_type=dish.veg_type,
            jain_friendly=dish.jain_friendly,
            spice_level=dish.spice_level,
            allergens=list(dish.allergens),
            price=dish.price,
            prep_minutes=dish.prep_minutes,
            rating=dish.rating,
        )
        for dish in dishes
    ]


def restaurant_count(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(Restaurant)) or 0
