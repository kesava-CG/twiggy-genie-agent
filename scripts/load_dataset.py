"""Apply migrations if needed and load the catalogue into DATABASE_URL."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.config import get_settings
from backend.app.db import make_engine, make_session_factory, session_scope
from backend.app.migrate import prepare_database
from backend.app.services.dataset_loader import load_dataset


def main() -> None:
    settings = get_settings()
    prepare_database(settings.database_url)
    engine = make_engine(settings.database_url)
    factory = make_session_factory(engine)
    with session_scope(factory) as session:
        restaurants, dishes = load_dataset(session, settings.dataset_dir)
    print(f"Loaded {restaurants} restaurants and {dishes} dishes.")
    engine.dispose()


if __name__ == "__main__":
    main()
