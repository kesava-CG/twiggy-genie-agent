import zipfile
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from backend.app.config import PROJECT_ROOT
from backend.app.models import Order, User
from backend.app.services.dataset_loader import DatasetError, catalogue_counts, load_dataset
from scripts.release import (
    ARCHIVE_NAME,
    OFFICIAL_ARCHIVE_SHA256,
    OFFICIAL_HASHES,
    extract_official_archive,
    verify_official_archive,
    verify_official_dataset,
)
from tests.conftest import _test_database_url


def _official_archive() -> Path:
    candidates = (
        PROJECT_ROOT / ARCHIVE_NAME,
        Path.home() / "Downloads" / ARCHIVE_NAME,
    )
    for path in candidates:
        if path.is_file():
            return path
    raise AssertionError("Official dataset archive is not available locally")


def test_official_dataset_hashes_match():
    dataset_dir = Path(__file__).resolve().parents[1] / "twiggy_genie_v1"
    verify_official_dataset(dataset_dir)
    assert set(OFFICIAL_HASHES) == {"restaurants.json", "dishes.json", "intents.json"}


def test_official_archive_hash_matches_and_extracts_safely(tmp_path):
    archive = _official_archive()
    verify_official_archive(archive)
    assert OFFICIAL_ARCHIVE_SHA256 == (
        "C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F"
    )
    extract_official_archive(archive, tmp_path)
    verify_official_dataset(tmp_path)
    assert (tmp_path / "restaurants.json").is_file()
    assert not (tmp_path.parent / "restaurants.json").exists()


def test_release_rejects_a_changed_archive(tmp_path):
    archive = tmp_path / ARCHIVE_NAME
    archive.write_bytes(b"not-the-official-archive")
    with pytest.raises(DatasetError, match="archive"):
        verify_official_archive(archive)


def test_release_rejects_path_traversal_and_unexpected_locations(tmp_path):
    traversal = tmp_path / "traversal.zip"
    with zipfile.ZipFile(traversal, "w") as archive:
        archive.writestr("twiggy_genie_v1/../escape.json", "[]")
    with pytest.raises(DatasetError, match="path traversal"):
        extract_official_archive(traversal, tmp_path / "catalogue")

    unexpected = tmp_path / "unexpected.zip"
    with zipfile.ZipFile(unexpected, "w") as archive:
        archive.writestr("other/restaurants.json", "[]")
    with pytest.raises(DatasetError, match="unexpected file location"):
        extract_official_archive(unexpected, tmp_path / "catalogue")


def test_repeated_catalogue_load_keeps_users_and_exact_counts(client, engine, dataset_dir):
    registered = client.post(
        "/api/auth/register",
        json={
            "email": "release-keep-user@example.com",
            "password": "correct-horse",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 5000,
        },
    )
    assert registered.status_code == 200, registered.text

    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    try:
        before_users = session.scalar(select(func.count()).select_from(User))
        first = load_dataset(session, dataset_dir)
        second = load_dataset(session, dataset_dir)
        session.commit()
        assert first == (120, 3000)
        assert second == (120, 3000)
        assert catalogue_counts(session) == (120, 3000)
        assert session.scalar(select(func.count()).select_from(User)) == before_users
        assert before_users == 1
    finally:
        session.close()


def test_repeated_release_preserves_users_and_orders(client, engine, monkeypatch, tmp_path):
    registered = client.post(
        "/api/auth/register",
        json={
            "email": "release-keep-order@example.com",
            "password": "correct-horse",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 5000,
            "address": "12 MG Road",
            "lat": 12.9716,
            "lng": 77.5946,
        },
    )
    assert registered.status_code == 200, registered.text
    headers = {"Authorization": f"Bearer {registered.json()['token']}"}
    added = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0001", "quantity": 1},
    )
    assert added.status_code == 200, added.text
    preview = client.post("/api/orders/preview", headers=headers, json={})
    assert preview.status_code == 200, preview.text
    placed = client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": preview.json()["confirmation_id"]},
    )
    assert placed.status_code == 200, placed.text
    order_id = placed.json()["id"]

    monkeypatch.setenv("DATABASE_URL", _test_database_url())
    monkeypatch.setenv("DATASET_ARCHIVE", str(_official_archive()))
    monkeypatch.setenv("DATASET_DIR", str(tmp_path))
    from scripts.release import main as release_main

    release_main()
    release_main()

    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    try:
        assert session.scalar(select(func.count()).select_from(User)) == 1
        assert session.scalar(select(func.count()).select_from(Order)) == 1
        assert session.get(Order, order_id) is not None
        assert catalogue_counts(session) == (120, 3000)
    finally:
        session.close()


def test_release_rejects_a_changed_dataset_file(tmp_path):
    source = Path(__file__).resolve().parents[1] / "twiggy_genie_v1"
    for name in OFFICIAL_HASHES:
        (tmp_path / name).write_bytes((source / name).read_bytes())
    (tmp_path / "dishes.json").write_text("[]", encoding="utf-8")
    with pytest.raises(DatasetError, match="dishes.json"):
        verify_official_dataset(tmp_path)
