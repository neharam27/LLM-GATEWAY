"""
Serves the built web UI (frontend/dist) from the same origin as the API, so one
container is the whole product. Any path that isn't a real file falls back to
index.html, which lets a refresh on a client-side route like /requests/abc work.
API-looking paths never fall back: a mistyped /v1/... must be a JSON 404, not a
web page that a client would try to parse as JSON.
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

# First path segments that belong to the API and its tooling.
API_PREFIXES = ("v1", "health", "metrics", "docs", "redoc", "openapi.json")


def mount_frontend(app: FastAPI, dist: Path) -> bool:
    """Add the UI routes if `dist` holds a build. Call after every API route is
    registered: the catch-all must be the last route. Returns whether it mounted."""
    index = dist / "index.html"
    if not index.is_file():
        return False
    root = dist.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    async def web_ui(path: str):
        if path.split("/", 1)[0] in API_PREFIXES:
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (root / path).resolve()
        if path and candidate.is_file() and root in candidate.parents:
            # Built assets have content hashes in their names, so they never change.
            immutable = {"Cache-Control": "public, max-age=31536000, immutable"} if candidate.parent.name == "assets" else {}
            return FileResponse(candidate, headers=immutable)
        # A missing file (anything with an extension) is a real 404; only page-like
        # paths such as /requests/abc fall back to the app.
        if "." in path.rsplit("/", 1)[-1]:
            raise HTTPException(status_code=404, detail="Not Found")
        # Always revalidated, so a new deploy is picked up straight away.
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return True
