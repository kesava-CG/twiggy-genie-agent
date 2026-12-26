"""Serve the built React app without hiding API, health, or MCP routes."""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.app.config import PROJECT_ROOT

FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
_RESERVED_PREFIXES = ("api/", "api", "health", "mcp", "docs", "redoc", "openapi.json")


def mount_frontend(app: FastAPI, dist: Path | None = None) -> None:
    """Serve frontend/dist when a production build is present."""
    root = dist or FRONTEND_DIST
    index = root / "index.html"
    if not index.is_file():
        return

    assets = root / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="frontend-assets")

    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str) -> FileResponse:
        if _is_reserved(full_path):
            raise HTTPException(status_code=404, detail="Not found")
        candidate = (root / full_path).resolve()
        if candidate.is_file() and root.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(index)


def _is_reserved(full_path: str) -> bool:
    normalized = full_path.strip("/")
    if normalized in _RESERVED_PREFIXES or normalized.startswith("api/"):
        return True
    return normalized.startswith(("health/", "mcp/", "docs/", "redoc/"))
