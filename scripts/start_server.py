"""Start the API on 0.0.0.0 using PORT, with one worker."""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import uvicorn

from backend.app.config import get_settings


def require_single_worker() -> None:
    """Refuse host settings that would start more than one worker."""
    for name in ("WEB_CONCURRENCY", "UVICORN_WORKERS"):
        value = os.environ.get(name)
        if value not in (None, "", "1"):
            raise SystemExit("Twiggy Genie must run with exactly one worker")


def main() -> None:
    require_single_worker()
    settings = get_settings()
    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run(
        "backend.app.main:app",
        host="0.0.0.0",
        port=port,
        workers=1,
        proxy_headers=settings.trust_proxy_headers or settings.app_env == "production",
        forwarded_allow_ips=settings.forwarded_allow_ips,
    )


if __name__ == "__main__":
    main()
