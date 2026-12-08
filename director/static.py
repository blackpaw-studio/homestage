"""Static file serving for the built web UI (a Vite dist/ directory)."""

from __future__ import annotations

from pathlib import Path

from aiohttp import web

_NOT_FOUND = {"error": "not_found"}
_IMMUTABLE = "public, max-age=31536000, immutable"  # Vite names assets by content hash


def _resolve(root: Path, tail: str) -> Path | None:
    """A regular file strictly inside root, or None. Absolute or `..` tails resolve to None."""
    rel = tail.lstrip("/") or "index.html"
    try:
        candidate = (root / rel).resolve()
        candidate.relative_to(root)
    except (ValueError, OSError, RuntimeError):
        return None
    return candidate if candidate.is_file() else None


def static_handler(web_root: Path | None):
    root = None if web_root is None else web_root.resolve()

    async def handler(request: web.Request) -> web.StreamResponse:
        if root is None:
            return web.json_response(_NOT_FOUND, status=404)
        tail = request.match_info["tail"]
        file = _resolve(root, tail)
        if file is None:
            return web.json_response(_NOT_FOUND, status=404)
        cache = _IMMUTABLE if tail.startswith("assets/") else "no-cache"
        return web.FileResponse(file, headers={"Cache-Control": cache})

    return handler
