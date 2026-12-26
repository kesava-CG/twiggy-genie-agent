"""Load restaurants and dishes from the official JSON files.

The original ids are stored unchanged, because the automated tests use them.
Descriptions are stored as catalogue data. This loader does not interpret them.
"""

import json
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.models import Dish, Restaurant
from backend.app.schemas.dataset import DishRecord, RestaurantRecord

EXPECTED_RESTAURANTS = 120
EXPECTED_DISHES = 3000
EXPECTED_DISHES_PER_RESTAURANT = 25


class DatasetError(ValueError):
    """The dataset files are missing or do not match the expected catalogue."""


def _read_json(path: Path) -> list[dict]:
    if not path.is_file():
        raise DatasetError(f"Missing dataset file: {path}")
    with path.open(encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, list):
        raise DatasetError(f"{path.name} must contain a JSON list")
    return payload


def read_catalogue(dataset_dir: Path) -> tuple[list[RestaurantRecord], list[DishRecord]]:
    restaurants = [RestaurantRecord.model_validate(row) for row in _read_json(dataset_dir / "restaurants.json")]
    dishes = [DishRecord.model_validate(row) for row in _read_json(dataset_dir / "dishes.json")]
    _validate_catalogue(restaurants, dishes)
    return restaurants, dishes


def _validate_catalogue(restaurants: list[RestaurantRecord], dishes: list[DishRecord]) -> None:
    if len(restaurants) != EXPECTED_RESTAURANTS:
        raise DatasetError(f"Expected {EXPECTED_RESTAURANTS} restaurants, found {len(restaurants)}")
    if len(dishes) != EXPECTED_DISHES:
        raise DatasetError(f"Expected {EXPECTED_DISHES} dishes, found {len(dishes)}")

    restaurant_ids = [row.id for row in restaurants]
    dish_ids = [row.id for row in dishes]
    if len(set(restaurant_ids)) != len(restaurant_ids):
        raise DatasetError("Restaurant ids are not unique")
    if len(set(dish_ids)) != len(dish_ids):
        raise DatasetError("Dish ids are not unique")

    known = set(restaurant_ids)
    missing = sorted({dish.restaurant_id for dish in dishes} - known)
    if missing:
        raise DatasetError(f"Dishes refer to unknown restaurants: {', '.join(missing)}")

    counts: dict[str, int] = {}
    for dish in dishes:
        counts[dish.restaurant_id] = counts.get(dish.restaurant_id, 0) + 1
    wrong = sorted(rid for rid, count in counts.items() if count != EXPECTED_DISHES_PER_RESTAURANT)
    if wrong:
        raise DatasetError("Every restaurant must have 25 dishes")


def catalogue_counts(session: Session) -> tuple[int, int]:
    restaurants = session.scalar(select(func.count()).select_from(Restaurant)) or 0
    dishes = session.scalar(select(func.count()).select_from(Dish)) or 0
    return restaurants, dishes


def load_dataset(session: Session, dataset_dir: Path) -> tuple[int, int]:
    """Insert the catalogue once. A second call succeeds only when stored rows still match."""
    restaurants, dishes = read_catalogue(dataset_dir)
    existing_restaurants, existing_dishes = catalogue_counts(session)

    if existing_restaurants or existing_dishes:
        if (existing_restaurants, existing_dishes) != (EXPECTED_RESTAURANTS, EXPECTED_DISHES):
            raise DatasetError(
                "Database already has a partial catalogue. Refusing to load on top of it."
            )
        stored_restaurant_ids = set(session.scalars(select(Restaurant.id)))
        stored_dish_ids = set(session.scalars(select(Dish.id)))
        if stored_restaurant_ids != {row.id for row in restaurants}:
            raise DatasetError("Stored restaurant ids do not match the dataset")
        if stored_dish_ids != {row.id for row in dishes}:
            raise DatasetError("Stored dish ids do not match the dataset")
        _reject_content_drift(session, restaurants, dishes)
        return existing_restaurants, existing_dishes

    session.add_all(
        Restaurant(
            id=row.id,
            name=row.name,
            city=row.city,
            cuisine=row.cuisine,
            description=row.description,
            lat=row.lat,
            lng=row.lng,
            rating=row.rating,
            open_hours=row.open_hours,
            is_open=row.is_open,
            price_band=row.price_band,
        )
        for row in restaurants
    )
    session.flush()
    session.add_all(
        Dish(
            id=row.id,
            restaurant_id=row.restaurant_id,
            name=row.name,
            veg_type=row.veg_type,
            jain_friendly=row.jain_friendly,
            spice_level=row.spice_level,
            allergens=row.allergens,
            price=row.price,
            prep_minutes=row.prep_minutes,
            rating=row.rating,
        )
        for row in dishes
    )
    session.flush()
    counts = catalogue_counts(session)
    if counts != (EXPECTED_RESTAURANTS, EXPECTED_DISHES):
        raise DatasetError("Loaded catalogue counts do not match the official dataset")
    return counts


def _reject_content_drift(
    session: Session,
    restaurants: list[RestaurantRecord],
    dishes: list[DishRecord],
) -> None:
    """Refuse a reload when stored catalogue fields differ from the source files."""
    stored_restaurants = {row.id: row for row in session.scalars(select(Restaurant))}
    for source in restaurants:
        stored = stored_restaurants[source.id]
        if (
            stored.name != source.name
            or stored.city != source.city
            or stored.cuisine != source.cuisine
            or stored.description != source.description
            or stored.lat != source.lat
            or stored.lng != source.lng
            or stored.rating != source.rating
            or stored.open_hours != source.open_hours
            or stored.is_open != source.is_open
            or stored.price_band != source.price_band
        ):
            raise DatasetError(
                "Stored catalogue content differs from the dataset: "
                f"restaurant {source.id}. Refusing to overwrite it."
            )

    stored_dishes = {row.id: row for row in session.scalars(select(Dish))}
    for source in dishes:
        stored = stored_dishes[source.id]
        if (
            stored.restaurant_id != source.restaurant_id
            or stored.name != source.name
            or stored.veg_type != source.veg_type
            or stored.jain_friendly != source.jain_friendly
            or stored.spice_level != source.spice_level
            or stored.allergens != source.allergens
            or stored.price != source.price
            or stored.prep_minutes != source.prep_minutes
            or stored.rating != source.rating
        ):
            raise DatasetError(
                "Stored catalogue content differs from the dataset: "
                f"dish {source.id}. Refusing to overwrite it."
            )
