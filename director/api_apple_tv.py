"""The Apple TV API: the library with what each one plays, Add Apple TV, removal, the app list
and a thumbnail of the current artwork. Every route sits behind the app-wide origin_guard.

Credentials are write-only: nothing here serializes a `Credentials` or the library's creds,
and every error is a code. Pairing shares the receiver wizard's gate, so `busy` answers while
either flow pairs.
"""

from __future__ import annotations

import io
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from aiohttp import web
from PIL import Image

from director.api_receiver import PIN_RE, STATUS_FOR, BadRequest, _body, private_ipv4
from director.apple_tv_pyatv import FoundAppleTv, LinkError
from director.apple_tv_setup import AppleTvSetup, AppleTvSetupError
from director.apple_tv_store import MAX_DEVICES, AppleTv, Library
from director.now_playing import NotPaired
from director.now_playing_state import NpState
from director.settings import EffectiveSettings

_LOGGER = logging.getLogger(__name__)
ARTWORK_THUMB = 160  # the UI's chips are 36 × 20; this covers 2x and a larger tile
JPEG_QUALITY = 80
CODES = {**STATUS_FOR, "too_many": 409, "wrong_step": 409, "in_use": 409, "needs_repair": 409, "bad_protocol": 400}


class ServiceLike(Protocol):
    def state(self, device_id: str) -> NpState | None: ...

    def retry_in(self, device_id: str) -> int | None: ...

    def artwork(self, device_id: str) -> Image.Image | None: ...

    def apps(self, device_id: str) -> list[tuple[str, str]] | None: ...

    async def refresh_apps(self, device_id: str) -> list[tuple[str, str]]: ...

    def reconcile(self, restart: frozenset[str] = frozenset()) -> None: ...


class StoreLike(Protocol):
    @property
    def library(self) -> Library: ...

    def remove(self, device_id: str) -> Library: ...


def _error(code: str, **extra: Any) -> web.Response:
    return web.json_response({"error": code, **extra}, status=CODES.get(code, 400))


def found_json(found: FoundAppleTv) -> dict[str, Any]:
    return {"id": found.id, "name": found.name, "model": found.model, "ip": found.ip, "companion": found.companion,
            "added": found.added}


def playing_json(state: NpState | None) -> dict[str, Any] | None:
    if state is None or state.status != "connected":
        return None
    return {"play_state": state.play_state, "app_id": state.app_id, "app_name": state.app_name,
            "title": state.title, "series": state.series, "season": state.season, "episode": state.episode,
            "artist": state.artist, "has_artwork": False}


def device_json(device: AppleTv, service: ServiceLike, settings: EffectiveSettings) -> dict[str, Any]:
    state = service.state(device.id)
    playing = playing_json(state)
    if playing is not None:
        playing["has_artwork"] = service.artwork(device.id) is not None
    sources, rules = settings.uses_apple_tv(device.id)
    return {
        "id": device.id, "name": device.name, "model": device.model, "address": device.address,
        "paired": {"airplay": device.paired.airplay, "companion": device.paired.companion},
        "status": "connecting" if state is None else state.status,
        "retry_in_s": service.retry_in(device.id),
        "now_playing": playing,
        "recent_apps": [{"bundle_id": a.bundle_id, "name": a.name} for a in device.recent_apps],
        "used_by": {"sources": list(sources), "rules": list(rules)},
    }


def apps_json(apps: list[tuple[str, str]]) -> dict[str, Any]:
    return {"apps": [{"bundle_id": bundle_id, "name": name} for bundle_id, name in apps]}


def thumbnail_jpeg(image: Image.Image) -> bytes:
    small = image.convert("RGB")
    small.thumbnail((ARTWORK_THUMB, ARTWORK_THUMB), Image.LANCZOS)
    out = io.BytesIO()
    small.save(out, format="JPEG", quality=JPEG_QUALITY)
    return out.getvalue()


Handler = Callable[[web.Request], Awaitable[web.Response]]


def _coded(handler: Handler) -> Handler:
    """Bad bodies are 400 (415 for a non-JSON body); setup and link failures are their codes."""

    async def wrapped(request: web.Request) -> web.Response:
        try:
            return await handler(request)
        except BadRequest as exc:
            status = 415 if exc.code == "unsupported_media_type" else 400
            return web.json_response({"error": exc.code}, status=status)
        except AppleTvSetupError as exc:
            return _error(exc.code)
        except NotPaired:
            return _error("not_paired")
        except LinkError as exc:
            return _error(exc.kind)

    return wrapped


def install_apple_tvs(app: web.Application, setup: AppleTvSetup, service: ServiceLike, store: StoreLike,
                      settings: Callable[[], EffectiveSettings]) -> None:
    """Add the /api/apple-tvs routes. Call before install_v2 (its catch-all GET must stay last)."""

    def device_or_404(request: web.Request) -> AppleTv | web.Response:
        device = store.library.get(request.match_info["device_id"])
        return _error("not_found") if device is None else device

    async def list_devices(_request: web.Request) -> web.Response:
        current = settings()
        devices = [device_json(d, service, current) for d in store.library.devices]
        return web.json_response({"devices": devices, "max": MAX_DEVICES})

    async def discover(request: web.Request) -> web.Response:
        await _body(request)
        return web.json_response({"apple_tvs": [found_json(f) for f in await setup.discover()]})

    async def scan(request: web.Request) -> web.Response:
        body = await _body(request, required=("ip",))
        found = await setup.scan(private_ipv4(body["ip"]))
        return _error("not_found") if found is None else web.json_response({"apple_tv": found_json(found)})

    async def pair_start(request: web.Request) -> web.Response:
        body = await _body(request, required=("device", "protocol"), optional=("session_id",))
        session_id = await setup.start_pair(body["device"], body["protocol"], session_id=body.get("session_id"))
        return web.json_response({"session_id": session_id})

    async def pair_finish(request: web.Request) -> web.Response:
        body = await _body(request, required=("session_id", "pin"))
        if not PIN_RE.fullmatch(body["pin"] or ""):
            raise BadRequest("bad_pin")
        return web.json_response(await setup.finish(body["session_id"], body["pin"]))

    async def pair_skip(request: web.Request) -> web.Response:
        body = await _body(request, required=("session_id",))
        return web.json_response(await setup.skip(body["session_id"]))

    async def pair_cancel(request: web.Request) -> web.Response:
        await _body(request)
        await setup.cancel()
        return web.json_response({"ok": True})

    async def remove(request: web.Request) -> web.Response:
        device = device_or_404(request)
        if isinstance(device, web.Response):
            return device
        sources, rules = settings().uses_apple_tv(device.id)
        if sources or rules:
            return _error("in_use", sources=list(sources), rules=list(rules))
        store.remove(device.id)
        service.reconcile()
        _LOGGER.info("Apple TV %s removed", device.id)
        return web.json_response({"ok": True})

    async def apps(request: web.Request) -> web.Response:
        device = device_or_404(request)
        if isinstance(device, web.Response):
            return device
        if not device.paired.companion:
            return _error("not_paired")
        loaded = service.apps(device.id)
        return web.json_response(apps_json(loaded if loaded is not None else await service.refresh_apps(device.id)))

    async def refresh_apps(request: web.Request) -> web.Response:
        device = device_or_404(request)
        if isinstance(device, web.Response):
            return device
        await _body(request)
        return web.json_response(apps_json(await service.refresh_apps(device.id)))

    async def artwork(request: web.Request) -> web.Response:
        device = device_or_404(request)
        if isinstance(device, web.Response):
            return device
        image = service.artwork(device.id)
        if image is None:
            return _error("not_found")
        return web.Response(body=thumbnail_jpeg(image), content_type="image/jpeg",
                            headers={"Cache-Control": "no-store"})

    app.router.add_get("/api/apple-tvs", list_devices)
    for path, handler in (("discover", discover), ("scan", scan), ("pair/start", pair_start),
                          ("pair/finish", pair_finish), ("pair/skip", pair_skip), ("pair/cancel", pair_cancel)):
        app.router.add_post(f"/api/apple-tvs/{path}", _coded(handler))
    app.router.add_delete("/api/apple-tvs/{device_id}", _coded(remove))
    app.router.add_get("/api/apple-tvs/{device_id}/apps", _coded(apps))
    app.router.add_post("/api/apple-tvs/{device_id}/apps/refresh", _coded(refresh_apps))
    app.router.add_get("/api/apple-tvs/{device_id}/artwork", _coded(artwork))
