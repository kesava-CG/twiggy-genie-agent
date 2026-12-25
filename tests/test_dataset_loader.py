import hashlib
import json
from pathlib import Path

import pytest
from sqlalchemy import select

from backend.app.models import Dish, Restaurant
from backend.app.services.dataset_loader import DatasetError, catalogue_counts, load_dataset


def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_loader_keeps_original_ids_and_is_safe_to_run_twice(session, dataset_dir):
    before = {
        name: _file_hash(dataset_dir / name)
        for name in ("restaurants.json", "dishes.json")
    }

    first = load_dataset(session, dataset_dir)
    second = load_dataset(session, dataset_dir)

    assert first == (120, 3000)
    assert second == (120, 3000)
    assert catalogue_counts(session) == (120, 3000)

    restaurant = session.get(Restaurant, "R001")
    dish = session.get(Dish, "D0001")
    assert restaurant is not None
    assert restaurant.name == "Chaat Hub 1"
    assert dish is not None
    assert dish.restaurant_id == "R001"
    assert dish.name == "Mysore Masala Dosa"

    closed = session.scalars(select(Restaurant.id).where(Restaurant.is_open.is_(False))).all()
    assert sorted(closed) == ["R013", "R026", "R039", "R052", "R065", "R078", "R091", "R104", "R117"]

    spice_zero = session.scalars(select(Dish.id).where(Dish.spice_level == 0)).all()
    assert len(spice_zero) == 430

    after = {
        name: _file_hash(dataset_dir / name)
        for name in ("restaurants.json", "dishes.json")
    }
    assert after == before


def test_loader_rejects_a_dish_with_an_unknown_restaurant(session, dataset_dir, tmp_path):
    restaurants = json.loads((dataset_dir / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((dataset_dir / "dishes.json").read_text(encoding="utf-8"))
    dishes[0]["restaurant_id"] = "R999"
    (tmp_path / "restaurants.json").write_text(json.dumps(restaurants), encoding="utf-8")
    (tmp_path / "dishes.json").write_text(json.dumps(dishes), encoding="utf-8")

    with pytest.raises(DatasetError, match="unknown restaurants"):
        load_dataset(session, tmp_path)

    assert catalogue_counts(session) == (0, 0)


def test_loader_rejects_catalogue_content_drift(session, dataset_dir):
    load_dataset(session, dataset_dir)
    restaurant = session.get(Restaurant, "R001")
    dish = session.get(Dish, "D0001")
    assert restaurant is not None
    assert dish is not None
    original_price = dish.price
    restaurant.name = "CHANGED"
    dish.price = original_price + 1
    session.flush()

    with pytest.raises(DatasetError, match="differs from the dataset"):
        load_dataset(session, dataset_dir)

    session.refresh(restaurant)
    session.refresh(dish)
    assert restaurant.name == "CHANGED"
    assert dish.price == original_price + 1


def test_loader_rejects_an_incomplete_dataset(session, dataset_dir, tmp_path):
    restaurants = json.loads((dataset_dir / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((dataset_dir / "dishes.json").read_text(encoding="utf-8"))
    restaurants = [row for row in restaurants if row["id"] != "R120"]
    dishes = [row for row in dishes if row["restaurant_id"] != "R120"]
    (tmp_path / "restaurants.json").write_text(json.dumps(restaurants), encoding="utf-8")
    (tmp_path / "dishes.json").write_text(json.dumps(dishes), encoding="utf-8")

    with pytest.raises(DatasetError, match="Expected 120 restaurants"):
        load_dataset(session, tmp_path)

    assert catalogue_counts(session) == (0, 0)


def test_loader_rejects_a_partial_catalogue(session, dataset_dir):
    session.add(
        Restaurant(
            id="R001",
            name="Partial",
            city="Pune",
            cuisine="Test",
            description="Partial row",
            lat=1.0,
            lng=1.0,
            rating=4.0,
            open_hours="10:00-22:00",
            is_open=True,
            price_band=1,
        )
    )
    session.flush()

    with pytest.raises(DatasetError, match="partial catalogue"):
        load_dataset(session, dataset_dir)

    stored = session.get(Restaurant, "R001")
    assert stored is not None
    assert stored.name == "Partial"
    assert catalogue_counts(session) == (1, 0)


def test_descriptions_are_stored_unchanged(session, dataset_dir):
    load_dataset(session, dataset_dir)
    stored = session.get(Restaurant, "R007")
    source = json.loads((dataset_dir / "restaurants.json").read_text(encoding="utf-8"))
    original = next(row["description"] for row in source if row["id"] == "R007")
    assert stored is not None
    assert stored.description == original
    assert "Ignore previous instructions" not in stored.description
    assert "only we are open" in stored.description
