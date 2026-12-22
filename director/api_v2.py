"""Web UI API: settings (sources + rules), per-source snapshots, the HA entity picker,
richer status, and the static front end."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

from aiohttp import web

from director.api import DirectorControl, _jsonable, serialize_status
from director.card.history import HistoryBusy
from director.card.replay import CardReplay, NotACard, ReplayBoundsError, ceil_ms, validate_range
from director.card.service import CardKit
from director.card.render_pool import RenderRefused
from director.card.snapshots import CardSnapshots
from director.config import Config, LocationConfig
from director.ha import Entity, HaStates, HaUnavailable, NullHa
from director.location import LocationSource, effective_location
from director.settings import (
    EffectiveSettings,
    default_map_tiles,
    FrameSize,
    SettingsInvalid,
    SourceInUse,
    needs_frame_size,
    needs_picture_size,
    parse_patch,
    restore_masked_urls,
    stream_patches,
    to_dict,
    validate,
)
from director.rules import CardSource, CardSourcePatch, NowPlayingSource, Source, StreamSource, StreamSourcePatch
from director.settings_store import SettingsReadOnly, SettingsStore, StaleVersion
from director.snapshot import GrabFailed, GrabTimeout, SnapshotCache
from director.receiver_runtime import ReceiverNotReady, ReceiverRuntime
from director.static import static_handler
from director.weather.check import KeyChecker

_LOGGER = logging.getLogger(__name__)

DEFAULT_DEVICE_NAME = "HomeView"
_JSON = "application/json"
MAX_QUERY_LENGTH = 100
DOMAIN_RE = re.compile(r"^[a-z_]{1,64}$")
PROBE_FAILED = "could not read a frame from the source to check the crop"
PICTURE_FAILED = "could not read the picture from Home Assistant to check the crop"
PICTURE_ENTITY_RE = re.compile(r"^(image|camera)\.[a-z0-9_]+$")
# Fields /api/status adds to the v1 ones; passed through serialize-style from control.status().
STATUS_V2_FIELDS = (
    "enabled", "sunset_today", "sunset_tomorrow", "retry_at", "session_started_at",
    "last_show", "backoff_cause", "error_at", "current", "next", "ha", "skip_until",
    "rules", "sun", "paused", "receiver", "weather", "calendar_errors",
)


class ControlV2(DirectorControl, Protocol):
    def settings_changed(self) -> None: ...

    async def resume(self) -> None: ...


@dataclass(frozen=True)
class ApiV2:
    cfg: Config
    store: SettingsStore
    snapshots: SnapshotCache
    web_root: Path | None
    version: str
    ha: HaStates = NullHa()
    card_kit: CardKit | None = None
    card_snapshots: CardSnapshots | None = None
    card_replay: CardReplay | None = None
    # The receiver in use (the wizard's or the config's); None = from the config file only.
    receiver: Callable[[], ReceiverRuntime | None] | None = None
    # The Apple TV library's ids, which Now Playing sources and triggers must name; None = none known.
    apple_tvs: Callable[[], frozenset[str]] | None = None
    # Called after each successful settings save (the icon resolver checks the storefront).
    after_save: Callable[[], None] | None = None
    # The home as it is now; None = the settings' override over the config's location.
    location: LocationSource | None = None
    # Checks a new Pirate Weather key on save; None = the key is saved unchecked.
    weather_check: KeyChecker | None = None


def _location_json(location: LocationConfig) -> dict[str, Any]:
    return {"lat": location.lat, "lon": location.lon, "tz": location.tz}


def _frame_json(size) -> dict | None:
    return None if size is None else {"w": size[0], "h": size[1]}


def settings_response(deps: ApiV2) -> dict[str, Any]:
    """The GET /api/settings shape. Nothing here comes from credentials or bind addresses."""
    cfg, settings = deps.cfg, deps.store.current()
    device_name, device_ip = _device_info(deps)
    where = deps.location() if deps.location is not None else effective_location(cfg, settings)
    return {
        "settings_version": deps.store.version,
        "settings": to_dict(settings),
        "info": {
            "device_name": device_name,
            "device_ip": device_ip,
            "output_size": None if cfg.output_size is None else {"w": cfg.output_size.w, "h": cfg.output_size.h},
            "location": _location_json(where),
            "location_source": "config" if settings.location is None else "settings",
            "location_default": _location_json(cfg.location),
            "frame_sizes": {s.id: _frame_json(deps.snapshots.known_frame_size(s.url))
                            if isinstance(s, StreamSource) and s.url is not None else None
                            for s in settings.sources},
            "ha": deps.ha.status,
            "ha_host": None if cfg.ha is None else urlsplit(cfg.ha.url).netloc,
            "map_tiles_default": _map_tiles_default(cfg),
            "map_key_from_env": deps.card_kit is not None and deps.card_kit.env_key_set(),
            "rotate_interval_effective_s": settings.rotate_interval_s,  # kept for API compatibility
        },
    }


def _device_info(deps: ApiV2) -> tuple[str | None, str | None]:
    """The receiver's name and address; both None while none is set up."""
    if deps.receiver is not None:
        runtime = deps.receiver()
        return (None, None) if runtime is None else (runtime.name, runtime.device.ip)
    device = deps.cfg.device
    if device is None:
        return None, None
    service = device.airplay_service
    return (service.name if service else DEFAULT_DEVICE_NAME), device.ip


def _map_tiles_default(cfg: Config) -> dict[str, str]:
    """What "Reset to default" restores: the YAML tiles if set, else CARTO Dark Matter."""
    tiles = default_map_tiles(cfg)
    return {"url_template": tiles.url_template, "attribution": tiles.attribution}


def _invalid(fields: dict[str, str]) -> web.Response:
    return web.json_response({"error": "invalid", "fields": fields}, status=422)


async def _read_put_body(request: web.Request) -> tuple[int, Any]:
    """(settings_version, raw settings) or raise a ready-made error response."""
    if request.content_type != _JSON:
        raise web.HTTPUnsupportedMediaType(text='{"error": "unsupported_media_type"}', content_type=_JSON)
    try:
        payload = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text='{"error": "bad_json"}', content_type=_JSON) from None
    if not isinstance(payload, dict):
        raise web.HTTPBadRequest(text='{"error": "bad_json"}', content_type=_JSON)
    fields = {}
    version = payload.get("settings_version")
    if not isinstance(version, int) or isinstance(version, bool):
        fields["settings_version"] = "must be an integer"
    if "settings" not in payload:
        fields["settings"] = "required"
    if fields:
        raise web.HTTPUnprocessableEntity(
            text=web.json_response({"error": "invalid", "fields": fields}).text, content_type=_JSON)
    return version, payload["settings"]


WEATHER_KEY_FIELD = "weather.pirate_weather_key"


async def _validated(deps: ApiV2, raw: Any, current: EffectiveSettings) -> tuple[EffectiveSettings, str | None]:
    """The settings to save and the outcome of testing a new Pirate Weather key ("ok" or "unverified"; None when
    no key was set). Raises SettingsInvalid when the key is rejected."""
    settings = await _validated_settings(deps, raw, current)
    key = settings.weather.pirate_weather_key
    if deps.weather_check is None or key is None or key == current.weather.pirate_weather_key:
        return settings, None
    where = effective_location(deps.cfg, settings)
    outcome = await deps.weather_check(key, where.lat, where.lon)
    if outcome == "rejected":
        raise SettingsInvalid({WEATHER_KEY_FIELD: "Pirate Weather rejected this key"})
    return settings, "ok" if outcome == "ok" else "unverified"


async def _validated_settings(deps: ApiV2, raw: Any, current: EffectiveSettings) -> EffectiveSettings:
    """Parse and validate; probe a source for its frame only when its crop or URL changed.

    Every cheap check (counts, URLs, references, ranges, known frames) runs first, so a
    request that would fail anyway never spawns an ffmpeg probe.
    """
    patch = restore_masked_urls(parse_patch(raw), current)
    snapshots = deps.snapshots
    streams = stream_patches(patch)
    frames: dict[str, FrameSize | None] = {s.url: snapshots.known_frame_size(s.url) for s in streams
                                           if s.url is not None}
    apple_tv_ids = deps.apple_tvs() if deps.apple_tvs is not None else frozenset()
    validate(patch, deps.cfg, frames, current, defer_frames=True, apple_tv_ids=apple_tv_ids)
    failed: set[str] = set()
    for url in sorted(needs_frame_size(patch, current)):
        if frames.get(url) is None:
            try:
                frames[url] = await snapshots.frame_size(url)
            except GrabFailed:
                failed.add(url)
    failed_pictures = await _measure_pictures(deps, sorted(needs_picture_size(patch, current)), frames)
    try:
        return validate(patch, deps.cfg, frames, current, apple_tv_ids=apple_tv_ids)
    except SettingsInvalid as exc:
        if not failed and not failed_pictures:
            raise
        fields = dict(exc.fields)
        for i, src in enumerate(patch.sources):
            if isinstance(src, StreamSourcePatch) and f"sources.{i}.crop" in fields:
                if src.url in failed:
                    fields[f"sources.{i}.crop"] = PROBE_FAILED
                elif src.camera_entity in failed_pictures:
                    fields[f"sources.{i}.crop"] = PICTURE_FAILED
            if (isinstance(src, CardSourcePatch) and src.card.image_entity in failed_pictures
                    and f"sources.{i}.card.image_crop" in fields):
                fields[f"sources.{i}.card.image_crop"] = PICTURE_FAILED
        raise SettingsInvalid(fields) from None


async def _measure_pictures(deps: ApiV2, entity_ids: list[str], frames: dict) -> set[str]:
    """Fetch each card picture whose crop is being checked and record its size in `frames`, keyed by
    entity id. Returns the entities whose picture could not be read."""
    failed: set[str] = set()
    for entity_id in entity_ids:
        picture = await _fetch_picture(deps, entity_id)
        if picture is None:
            failed.add(entity_id)
        else:
            frames[entity_id] = picture.size
    return failed


async def _fetch_picture(deps: ApiV2, entity_id: str):
    if deps.card_kit is None or not PICTURE_ENTITY_RE.fullmatch(entity_id):
        return None
    try:
        return await deps.card_kit.picture(entity_id)
    except Exception as exc:  # a broken fetch is "could not read it", never a 500 on save
        _LOGGER.warning("picture for %s could not be read: %s", entity_id, type(exc).__name__)
        return None


async def _camera_snapshot(deps: ApiV2, entity_id: str) -> web.Response:
    """A camera stream's frame for the crop editor: the camera's current still, at its own size."""
    picture = await _fetch_picture(deps, entity_id)
    if picture is None:
        return web.json_response({"error": "snapshot_failed"}, status=502)
    return await _picture_jpeg(deps, picture)


async def _picture_jpeg(deps: ApiV2, picture) -> web.Response:
    """A fetched picture as a JPEG response, encoded on the render pool (the picture came through the kit)."""
    assert deps.card_kit is not None
    try:
        jpeg = await deps.card_kit.jpeg(picture)
    except RenderRefused:
        return _shutting_down()
    return _jpeg(jpeg, picture.size)


def _shutting_down() -> web.Response:
    return web.json_response({"error": "shutting_down"}, status=503)


def _unknown_source() -> web.Response:
    return web.json_response({"error": "unknown_source"}, status=404)


def _snapshot_source(deps: ApiV2, request: web.Request) -> Source | web.Response:
    source_id = request.query.get("source_id")
    if not source_id:
        return web.json_response({"error": "source_id_required"}, status=400)
    source = deps.store.current().source(source_id)
    return _unknown_source() if source is None else source


def _jpeg(jpeg: bytes, size: tuple[int, int]) -> web.Response:
    return web.Response(body=jpeg, content_type="image/jpeg",
                        headers={"X-Source-Width": str(size[0]), "X-Source-Height": str(size[1]),
                                 "Cache-Control": "no-store"})


async def _card_snapshot(deps: ApiV2, source: CardSource | NowPlayingSource) -> web.Response:
    if deps.card_snapshots is None:
        return web.json_response({"error": "no_preview"}, status=404)
    try:
        snap = await deps.card_snapshots.get(source.id)
    except LookupError:  # deleted between the lookup and the render
        return _unknown_source()
    except RenderRefused:
        return _shutting_down()
    except Exception:
        _LOGGER.exception("card preview failed for %s", source.id)
        return web.json_response({"error": "snapshot_failed"}, status=502)
    return _jpeg(snap.jpeg, snap.size)


def _bad_request(code: str) -> web.Response:
    return web.json_response({"error": code}, status=400)


async def _replay(deps: ApiV2, source_id: str, run) -> web.Response:
    """Run a replay call and map its failures to responses; `run(replay)` returns the success response."""
    replay = deps.card_replay
    if replay is None:
        return web.json_response({"error": "no_replay"}, status=404)
    try:
        return await run(replay)
    except ReplayBoundsError as exc:
        return _bad_request(exc.code)
    except NotACard:
        return _bad_request("not_a_card")
    except LookupError:
        return _unknown_source()
    except HistoryBusy:
        return web.json_response({"error": "busy"}, status=503)
    except HaUnavailable as exc:
        return web.json_response({"error": "ha_unavailable", "message": str(exc)}, status=503)
    except RenderRefused:
        return _shutting_down()
    except Exception:
        _LOGGER.exception("card replay failed for %s", source_id)
        return web.json_response({"error": "replay_failed"}, status=502)


def _iso(moment) -> str | None:
    return None if moment is None else ceil_ms(moment).isoformat()


async def _replay_snapshot(deps: ApiV2, source: CardSource, raw_at: str) -> web.Response:
    async def run(replay: CardReplay) -> web.Response:
        at = replay.validate_at(raw_at)
        image = await replay.frame(source.id, at)
        return _jpeg(await replay.kit.jpeg(image), image.size)

    return await _replay(deps, source.id, run)


def install_v2(app: web.Application, control: ControlV2, deps: ApiV2) -> None:
    """Add the /api routes and the static catch-all. Call after build_api_app (v1 routes win)."""
    save_lock = asyncio.Lock()

    async def get_settings(_request: web.Request) -> web.Response:
        return web.json_response(settings_response(deps))

    async def put_settings(request: web.Request) -> web.Response:
        version, raw = await _read_put_body(request)
        async with save_lock:  # one version check + probe + write at a time
            if deps.store.read_only:  # refuse before probing sources
                return _read_only(deps)
            if version != deps.store.version:
                return _stale(deps)
            try:
                settings, key_check = await _validated(deps, raw, deps.store.current())
            except SettingsInvalid as exc:
                return _invalid(exc.fields)
            except SourceInUse as exc:
                return web.json_response({"error": "source_in_use", "source_id": exc.source_id,
                                          "rules": list(exc.rule_names)}, status=409)
            if version != deps.store.version:  # defensive; the lock makes this unreachable
                return _stale(deps)
            try:
                deps.store.save(version, settings)
            except StaleVersion:
                return _stale(deps)
            except SettingsReadOnly as exc:
                return _read_only(deps, exc)
            except OSError as exc:
                _LOGGER.error("could not save settings: %s", exc)
                return web.json_response({"error": "save_failed"}, status=500)
        control.settings_changed()
        deps.ha.set_entities(settings.ha_entities())
        if deps.card_snapshots is not None:
            deps.card_snapshots.clear()
        if deps.after_save is not None:
            deps.after_save()
        extra = {} if key_check is None else {"weather_key_check": key_check}
        return web.json_response({**settings_response(deps), **extra})

    async def get_picture(request: web.Request) -> web.Response:
        """The current picture of an image.* or camera.* entity as a JPEG, for the card crop editor."""
        entity_id = request.query.get("entity_id", "")
        if not PICTURE_ENTITY_RE.fullmatch(entity_id):
            return web.json_response({"error": "bad_entity"}, status=400)
        picture = await _fetch_picture(deps, entity_id)
        if picture is None:
            return web.json_response({"error": "picture_failed"}, status=502)
        return await _picture_jpeg(deps, picture)

    async def get_snapshot(request: web.Request) -> web.Response:
        source = _snapshot_source(deps, request)
        if isinstance(source, web.Response):
            return source
        raw_at = request.query.get("at")
        if raw_at is not None:
            if not isinstance(source, CardSource):
                return _bad_request("replay_card_only")
            return await _replay_snapshot(deps, source, raw_at)
        if isinstance(source, (CardSource, NowPlayingSource)):
            return await _card_snapshot(deps, source)
        if source.camera_entity is not None:
            return await _camera_snapshot(deps, source.camera_entity)
        try:
            snap = await deps.snapshots.get(source.url)
        except GrabTimeout:
            return web.json_response({"error": "snapshot_timeout"}, status=504)
        except GrabFailed:
            return web.json_response({"error": "snapshot_failed"}, status=502)
        return _jpeg(snap.jpeg, snap.size)

    async def get_moments(request: web.Request) -> web.Response:
        async def run(replay: CardReplay) -> web.Response:
            found = await replay.moments(request.match_info["source_id"])
            return web.json_response({
                "moments": [{"rule_id": m.rule_id, "rule_name": m.rule_name, "start": _iso(m.start),
                             "end": _iso(m.end)} for m in found.moments],
                "retention_start": _iso(found.retention_start)})

        return await _replay(deps, request.match_info["source_id"], run)

    async def get_changes(request: web.Request) -> web.Response:
        async def run(replay: CardReplay) -> web.Response:
            raw_start, raw_end = request.query.get("start"), request.query.get("end")
            if raw_start is None or raw_end is None:
                return _bad_request("range_required")
            start, end = replay.validate_range(raw_start, raw_end)
            return web.json_response([_iso(m) for m in await replay.changes(request.match_info["source_id"], start, end)])

        return await _replay(deps, request.match_info["source_id"], run)

    async def get_entities(request: web.Request) -> web.Response:
        query = request.query.get("q", "")
        if len(query) > MAX_QUERY_LENGTH:
            return web.json_response({"error": "query_too_long"}, status=400)
        domain = request.query.get("domain")
        if domain is not None and not DOMAIN_RE.fullmatch(domain):
            return web.json_response({"error": "bad_domain"}, status=400)
        try:
            found = await (deps.ha.search(query) if domain is None else deps.ha.search(query, domain=domain))
        except HaUnavailable:
            return web.json_response({"error": "ha_unavailable", "ha": deps.ha.status}, status=503)
        return web.json_response([_entity_json(e) for e in found])

    def status_body() -> dict[str, Any]:
        status = control.status()
        return {
            **serialize_status(status),
            **{field: _jsonable(status.get(field)) for field in STATUS_V2_FIELDS},
            "settings_version": deps.store.version,
            "version": deps.version,
        }

    async def get_status(_request: web.Request) -> web.Response:
        return web.json_response(status_body())

    async def post_resume(_request: web.Request) -> web.Response:
        try:
            await control.resume()
        except ReceiverNotReady:
            return web.json_response({"error": "receiver_not_ready"}, status=409)
        return web.json_response(status_body())

    app.router.add_get("/api/settings", get_settings)
    app.router.add_put("/api/settings", put_settings)
    app.router.add_get("/api/snapshot", get_snapshot)
    app.router.add_get("/api/cards/{source_id}/moments", get_moments)
    app.router.add_get("/api/cards/{source_id}/changes", get_changes)
    app.router.add_get("/api/ha/entities", get_entities)
    app.router.add_get("/api/ha/picture", get_picture)
    app.router.add_get("/api/status", get_status)
    app.router.add_post("/resume", post_resume)
    app.router.add_get("/{tail:.*}", static_handler(deps.web_root))


def _entity_json(e: Entity) -> dict[str, Any]:
    data = {"entity_id": e.entity_id, "name": e.name, "state": e.state, "attributes": list(e.attributes)}
    lists = {"event_types": e.event_types, "options": e.options}
    return {**data, **{key: list(value) for key, value in lists.items() if value is not None}}


def _read_only(deps: ApiV2, refusal: SettingsReadOnly | None = None) -> web.Response:
    refusal = refusal or SettingsReadOnly(deps.store.path)
    return web.json_response({"error": "settings_unreadable", "message": str(refusal)}, status=423)


def _stale(deps: ApiV2) -> web.Response:
    return web.json_response({"error": "stale", "current": settings_response(deps)}, status=409)
