"""Verify the official archive, migrate, and load the catalogue without dropping data."""

import hashlib
import os
import sys
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select

from backend.app.config import get_settings
from backend.app.db import make_engine, make_session_factory, session_scope
from backend.app.migrate import prepare_database
from backend.app.models import Dish, Restaurant
from backend.app.services.dataset_loader import (
    EXPECTED_DISHES,
    EXPECTED_RESTAURANTS,
    DatasetError,
    load_dataset,
)

ARCHIVE_NAME = "1797832421911-twiggy_genie_v1.zip"
OFFICIAL_ARCHIVE_SHA256 = "C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F"
ARCHIVE_ROOT = "twiggy_genie_v1"
EXPECTED_ARCHIVE_FILES = frozenset(
    {
        "README.md",
        "restaurants.csv",
        "restaurants.json",
        "dishes.csv",
        "dishes.json",
        "intents.json",
    }
)
OFFICIAL_HASHES = {
    "restaurants.json": "4B5456C2FC5D90E8F641A93BF0ED376503597E3EAB25F3B7B5B1142235EAED08",
    "dishes.json": "C83E1DEA36BC499CC46E5B01205694A7C3315D16720AB6CAEA08B3ED15B15C23",
    "intents.json": "9135AEE90A94CC974C912253203610D96D07E3C94F9AFA4B1B42BD012DF0A2BC",
}


def resolve_archive_path() -> Path:
    configured = os.environ.get("DATASET_ARCHIVE", "").strip()
    if configured:
        return Path(configured)
    return ROOT / ARCHIVE_NAME


def verify_official_archive(archive_path: Path) -> None:
    if not archive_path.is_file():
        raise DatasetError(f"Missing dataset archive: {archive_path.name}")
    digest = hashlib.sha256(archive_path.read_bytes()).hexdigest().upper()
    if digest != OFFICIAL_ARCHIVE_SHA256:
        raise DatasetError("Dataset archive does not match the official SHA-256")


def _archive_member_name(raw_name: str) -> str:
    name = raw_name.replace("\\", "/")
    path = PurePosixPath(name)
    if path.is_absolute() or name.startswith("/") or ":" in path.parts[0]:
        raise DatasetError("Dataset archive contains an absolute path")
    if any(part in {"", ".", ".."} for part in path.parts):
        raise DatasetError("Dataset archive contains a path traversal entry")
    return name.rstrip("/")


def extract_official_archive(archive_path: Path, dataset_dir: Path) -> None:
    """Extract only the expected catalogue files into dataset_dir."""
    dataset_dir.mkdir(parents=True, exist_ok=True)
    destination = dataset_dir.resolve()
    found: set[str] = set()
    with zipfile.ZipFile(archive_path) as archive:
        for info in archive.infolist():
            name = _archive_member_name(info.filename)
            if name == ARCHIVE_ROOT:
                continue
            prefix = f"{ARCHIVE_ROOT}/"
            if not name.startswith(prefix):
                raise DatasetError("Dataset archive contains an unexpected file location")
            relative = name[len(prefix) :]
            if relative not in EXPECTED_ARCHIVE_FILES or "/" in relative:
                raise DatasetError("Dataset archive contains an unexpected file location")
            target = (destination / relative).resolve()
            if target.parent != destination:
                raise DatasetError("Dataset archive contains a path traversal entry")
            target.write_bytes(archive.read(info))
            found.add(relative)
    missing = sorted(EXPECTED_ARCHIVE_FILES - found)
    if missing:
        raise DatasetError("Dataset archive is missing: " + ", ".join(missing))


def verify_official_dataset(dataset_dir: Path) -> None:
    for name, expected in OFFICIAL_HASHES.items():
        path = dataset_dir / name
        if not path.is_file():
            raise DatasetError(f"Missing dataset file: {name}")
        digest = hashlib.sha256(path.read_bytes()).hexdigest().upper()
        if digest != expected:
            raise DatasetError(f"{name} does not match the official SHA-256")


def main() -> None:
    settings = get_settings()
    archive_path = resolve_archive_path()
    verify_official_archive(archive_path)
    extract_official_archive(archive_path, settings.dataset_dir)
    verify_official_dataset(settings.dataset_dir)
    prepare_database(settings.database_url)
    engine = make_engine(settings.database_url)
    factory = make_session_factory(engine)
    try:
        with session_scope(factory) as session:
            restaurants, dishes = load_dataset(session, settings.dataset_dir)
            stored_restaurants = session.scalar(select(func.count()).select_from(Restaurant)) or 0
            stored_dishes = session.scalar(select(func.count()).select_from(Dish)) or 0
            if (restaurants, dishes) != (EXPECTED_RESTAURANTS, EXPECTED_DISHES):
                raise DatasetError("Loaded catalogue counts do not match the official dataset")
            if (stored_restaurants, stored_dishes) != (EXPECTED_RESTAURANTS, EXPECTED_DISHES):
                raise DatasetError("Database catalogue counts do not match the official dataset")
        print(
            f"Release ready: {stored_restaurants} restaurants and {stored_dishes} dishes."
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
