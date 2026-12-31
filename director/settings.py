"""Everyday settings editable from the web UI (schema 2: sources + rules) and their validation.

The YAML Config stays the source of defaults and of everything the UI can't edit.
`EffectiveSettings` is what the director uses; it is rebuilt from a validated
`SettingsPatch` and the YAML delays, never mutated. A v1 file (one source URL and
a sunset window) migrates to one source and one sun rule; see `migrate_v1`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import NamedTuple
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, StrictStr, ValidationError, field_validator

from director.activities.model import (
    AGENDA_TODAY, BRIEFING_DAY, TEMPLATE_TYPES, WEATHER_AIR, WEATHER_FORECAST, Activity, ActivityPatch, activity_player,
    activity_to_dict, is_virtual,
)
from director.agenda.config import (
    CALENDAR_TAGS, LIMIT_HELP, MAX_CALENDARS, CalendarSourceConfig, CalendarSourcePatch, check_calendar_sources,
    count_calendars, source_to_file, source_to_wire,
)
from director.config import Config, CropConfig, LocationConfig, RetryConfig
from director.map_tiles import MapTiles, check_attribution, check_key, check_template
from director.redact import holds_mask, mask_url
from director.weather.config import Provider, WeatherSettings
from director.weather.config import check_key as check_weather_key
from director.rules import (
    MAX_OFFSET_MIN,
    MAX_URL_LENGTH,
    Card,
    CardSource,
    CardSourcePatch,
    CropPatch,
    EventPlayer,
    HaEventTrigger,
    HaStateTrigger,
    NowPlayingSource,
    NowPlayingSourcePatch,
    NowPlayingTrigger,
    Rule,
    RulePatch,
    Source,
    SourcePatch,
    StreamSource,
    StreamSourcePatch,
    SunTrigger,
    rule_to_dict,
    slugify,
    source_to_dict,
)

SCHEMA = 2
MAX_RETRY_COUNT = 10
MAX_SOURCES = 20
MAX_RULES = 20
MAX_ACTIVITIES = 10
CALENDAR_ENTITY = re.compile(r"calendar\.[a-z0-9_]+")
MANUAL_RULE_ID = "manual"  # Play now's pseudo-rule; never a saved rule's id
NEW_ID = "new"  # the web UI's create routes (#/sources/new, #/rules/new); never a saved id
HA_CALENDAR_PREFIX = "calendar."  # HA calendar errors are hidden while HA is down; no saved id may look like one
URL_SCHEMES = ("http", "https", "rtsp", "rtsps")
_TRIGGER_TAGS = frozenset({"sun", "schedule", "ha_state", "now_playing", "weather", "sports"})
_SOURCE_TAGS = frozenset({"stream", "card", "now_playing"})
UNKNOWN_APPLE_TV = "unknown Apple TV: add it in Settings first"

MIGRATED_SOURCE_ID = "camera"
MIGRATED_SOURCE_NAME = "Camera"
MIGRATED_RULE_ID = "golden-hour"
MIGRATED_RULE_NAME = "Golden hour"


DEFAULT_STOREFRONT = "us"
STOREFRONT = re.compile(r"^[a-z]{2}$")
STOREFRONT_HELP = "must be a two-letter lowercase country code, like us or gb"

DEFAULT_ROTATE_S = 300
MIN_ROTATE_S = 15
MAX_ROTATE_S = 3600
MAX_ROTATE_MIN = MAX_ROTATE_S // 60  # the legacy minutes key's ceiling

DEFAULT_COMPACT_ROTATE_S = 10  # how long each later activity sits in the compact beside the island
MIN_COMPACT_ROTATE_S = 5
MAX_COMPACT_ROTATE_S = 60


class FrameSize(NamedTuple):
    w: int
    h: int


@dataclass(frozen=True)
class EffectiveSettings:
    enabled: bool
    retry: RetryConfig
    sources: tuple[Source, ...]
    rules: tuple[Rule, ...]
    map_tiles: MapTiles = MapTiles()
    icon_storefront: str = DEFAULT_STOREFRONT  # the App Store country app icons are looked up in
    rotate_interval_s: int = DEFAULT_ROTATE_S  # one slot of a rotation, in seconds (the stored value)
    activities: tuple[Activity, ...] = ()  # live activities, in priority order
    weather_alerts_seeded: bool = False  # the default "Weather alerts" activity has been offered once (or not covered)
    rain_seeded: bool = False  # the default built-in "Rain" activity has been offered once (or not needed)
    compact_rotate_s: int = DEFAULT_COMPACT_ROTATE_S  # the compact's rotation through the later activities
    location: LocationConfig | None = None  # the web override of the YAML location; None while unset
    weather: WeatherSettings = WeatherSettings()  # the rain provider and the Pirate Weather key
    calendars: tuple[str, ...] = ()  # HA calendar entities the agenda and next-up chip read; empty keeps both off
    calendar_sources: tuple[CalendarSourceConfig, ...] = ()  # native calendars: ICS links and CalDAV accounts

    def source(self, source_id: str) -> Source | None:
        return next((s for s in self.sources if s.id == source_id), None)

    def rule(self, rule_id: str) -> Rule | None:
        return next((r for r in self.rules if r.id == rule_id), None)

    def ha_entities(self) -> frozenset[str]:
        """Entity ids the rules and cards reference (what the HA client subscribes to).

        Cards count whether or not they are playing, so the editor's preview has live data.
        The listed calendars count too, so the agenda poller can tell when one changes.
        Virtual entities (nws, weather.rain, agenda.today, briefing.*) are served in-process, never asked of HA.
        """
        rules = (r.trigger.entity_id for r in self.rules if isinstance(r.trigger, (HaStateTrigger, HaEventTrigger)))
        expiries = (r.trigger.expires.entity for r in self.rules
                    if isinstance(r.trigger, HaStateTrigger) and r.trigger.expires is not None)
        cards = (e for s in self.sources if isinstance(s, CardSource) for e in card_entities(s.card))
        overlays = (e for s in self.sources if isinstance(s, StreamSource) and s.overlay is not None
                    for e in card_entities(s.overlay.card, with_image=False))
        activities = (e for a in self.activities for e in a.entities)
        everything = (*rules, *expiries, *cards, *overlays, *activities, *self.ha_players(), *self.calendars)
        return frozenset(e for e in everything if not is_virtual(e))

    def ha_players(self) -> frozenset[str]:
        """The HA media players any Now Playing source, event card, rule or activity names."""
        sources = (s.now_playing.entity_id for s in self.sources if isinstance(s, NowPlayingSource))
        rules = (r.trigger.entity_id for r in self.rules if isinstance(r.trigger, NowPlayingTrigger))
        activities = (activity_player(a.entity) for a in self.activities)
        cards = (player.entity_id for _, player in self._event_players())
        return frozenset(e for e in (*sources, *cards, *rules, *activities) if e is not None)

    def uses_apple_tv(self, device_id: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """(source names, rule names) that name this Apple TV: what blocks removing it."""
        playing = ((s.name, s.now_playing) for s in self.sources if isinstance(s, NowPlayingSource))
        sources = tuple(name for name, player in (*playing, *self._event_players()) if player.device_id == device_id)
        rules = tuple(r.name for r in self.rules
                      if isinstance(r.trigger, NowPlayingTrigger) and r.trigger.device_id == device_id)
        return sources, rules

    def _event_players(self) -> tuple[tuple[str, EventPlayer], ...]:
        """(source name, player) for every event card that names one."""
        return tuple((s.name, s.card.event.player) for s in self.sources
                     if isinstance(s, CardSource) and s.card.event is not None and s.card.event.player is not None)


def card_entities(card: Card, with_image: bool = True) -> tuple[str, ...]:
    """Every entity a card reads: its fields, its image and its map tracker. An overlay card's image is
    ignored (the video is its picture), so it is left out with `with_image=False`."""
    if card.layout == "event":  # its player is tracked by `ha_players`; New Year reads an entity too
        entity = None if card.event is None else card.event.entity
        return () if entity is None else (entity,)
    if card.layout == "agenda":
        return (AGENDA_TODAY,)  # it reads the day, whatever fields, picture or map the card also carries
    if card.layout == "briefing":
        return (WEATHER_FORECAST, WEATHER_AIR, BRIEFING_DAY, *(item.entity_id for item in card.briefing.items))
    image = (card.image_entity,) if card.image_entity and with_image else ()
    tracker = (card.map.tracker_entity,) if card.map else ()
    return (*(f.entity_id for f in card.fields), *image, *tracker)


class SettingsInvalid(ValueError):
    """Validation failed; `fields` maps a dotted field path to a message."""

    def __init__(self, fields: Mapping[str, str]) -> None:
        super().__init__("; ".join(f"{path}: {msg}" for path, msg in fields.items()))
        self.fields = dict(fields)


class SourceInUse(Exception):
    """A save removes a source that rules in the same save still reference (HTTP 409)."""

    def __init__(self, source_id: str, rule_names: tuple[str, ...]) -> None:
        super().__init__(f"source {source_id!r} is used by {', '.join(rule_names)}")
        self.source_id = source_id
        self.rule_names = rule_names


class UnknownSource(LookupError):
    """A request named a source id that doesn't exist (HTTP 404)."""


class NoSource(LookupError):
    """Play now without a source, and there is no source to fall back on (HTTP 409)."""


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class MapTilesPatch(_Model):
    """`api_key` is write-only: absent or null keeps the stored key, "" clears it.

    `api_key_set` is what GET returns in its place; it is accepted so a GET body can be sent
    straight back, and ignored.
    """

    url_template: StrictStr
    attribution: StrictStr
    api_key: StrictStr | None = None
    api_key_set: StrictBool | None = None


_Coord = StrictFloat | StrictInt


class LocationPatch(_Model):
    """A location override; bounds are checked here, the timezone by `_check_location`."""

    lat: _Coord = Field(ge=-90, le=90, allow_inf_nan=False)
    lon: _Coord = Field(ge=-180, le=180, allow_inf_nan=False)
    tz: StrictStr


class WeatherPatch(_Model):
    """`pirate_weather_key` is write-only: absent or null keeps the stored key, "" removes it. `key_set` and
    `key_hint` are what GET returns in its place; they are accepted so a GET body can be sent straight back, and
    ignored. Absent `provider` keeps the current one."""

    provider: Provider | None = None
    pirate_weather_key: StrictStr | None = Field(default=None, repr=False)
    key_set: StrictBool | None = None
    key_hint: StrictStr | None = None

    @field_validator("pirate_weather_key")
    @classmethod
    def _key_shape(cls, value: str | None) -> str | None:
        message = None if not value else check_weather_key(value)
        if message:
            raise ValueError(message)  # never the value: pydantic echoes only this text into the field error
        return value


class SettingsPatch(_Model):
    enabled: StrictBool
    retry_count: StrictInt
    sources: tuple[SourcePatch, ...]
    rules: tuple[RulePatch, ...]
    # Absent keeps the current tiles (a client that predates map tiles never resets them).
    map_tiles: MapTilesPatch | None = None
    # Absent or null keeps the current storefront.
    icon_storefront: StrictStr | None = None
    # Absent or null keeps the current interval. `_min` is the legacy key, converted; not both.
    rotate_interval_s: StrictInt | None = None
    rotate_interval_min: StrictInt | None = None
    # Absent or null keeps the current list; an empty list clears it.
    activities: tuple[ActivityPatch, ...] | None = None
    # Absent or null keeps the current flag, so a web save never clears it.
    weather_alerts_seeded: StrictBool | None = None
    rain_seeded: StrictBool | None = None
    # Absent or null keeps the current compact rotation.
    compact_rotate_s: StrictInt | None = None
    # Absent keeps the current override; null clears it back to the YAML location.
    location: LocationPatch | None = None
    # Absent or null keeps the current weather settings.
    weather: WeatherPatch | None = None
    # Absent or null keeps the current list; an empty list clears it.
    calendars: tuple[StrictStr, ...] | None = None
    # Absent or null keeps the current list; an empty list clears it.
    calendar_sources: tuple[CalendarSourcePatch, ...] | None = None


class _WindowV1(_Model):
    before_min: StrictInt
    after_min: StrictInt


class SettingsPatchV1(_Model):
    """The schema-1 file shape, read only to migrate it."""

    enabled: StrictBool
    source_url: StrictStr
    crop: CropPatch | None
    window: _WindowV1
    retry_count: StrictInt


# ---- parsing ----------------------------------------------------------------------------------


def _path(loc: tuple) -> str:
    """Dotted field path; drops the discriminated-union tag after 'trigger' and union member names."""
    parts: list[str] = []
    for i, part in enumerate(loc):
        text = str(part)
        if i and loc[i - 1] == "trigger" and text in _TRIGGER_TAGS:
            continue
        if i >= 2 and loc[i - 2] == "sources" and isinstance(loc[i - 1], int) and text in _SOURCE_TAGS:
            continue
        if i >= 2 and loc[i - 2] == "calendar_sources" and isinstance(loc[i - 1], int) and text in CALENDAR_TAGS:
            continue
        if i and loc[i - 1] == "template" and text in TEMPLATE_TYPES:
            continue
        if text in ("float", "int", "str", "bool") or "[" in text:
            continue
        parts.append(text)
    return ".".join(parts) or "settings"


def _fields(exc: ValidationError) -> dict[str, str]:
    fields: dict[str, str] = {}
    for err in exc.errors():
        msg = err["msg"].removeprefix("Value error, ")
        fields.setdefault(_path(err["loc"]), msg)
    return fields


def parse_patch(raw: object) -> SettingsPatch:
    """Shape, type and per-field range check; cross-item checks are validate()'s job."""
    try:
        return SettingsPatch.model_validate(raw)
    except ValidationError as exc:
        raise SettingsInvalid(_fields(exc)) from None


HIDDEN_SECRET_HELP = "the hidden password or token only carries over to an unchanged URL: type it again"


def restore_masked_urls(patch: SettingsPatch, current: EffectiveSettings) -> SettingsPatch:
    """A client's patch with each stream URL it sent back exactly as `to_dict` masked it replaced by the stored
    one. Any other URL holding a mask is refused: stored secrets must never follow an edited URL (to another
    host, say), nor be saved as the placeholder itself."""
    errors: dict[str, str] = {}

    def restored(i: int, src: SourcePatch) -> SourcePatch:
        if not isinstance(src, StreamSourcePatch) or src.url is None:
            return src
        saved = None if src.id is None else current.source(src.id)
        if isinstance(saved, StreamSource) and saved.url is not None and src.url == mask_url(saved.url):
            return src.model_copy(update={"url": saved.url})
        if holds_mask(src.url):
            errors[f"sources.{i}.url"] = HIDDEN_SECRET_HELP
        return src

    sources = tuple(restored(i, src) for i, src in enumerate(patch.sources))
    if errors:
        raise SettingsInvalid(errors)
    return patch.model_copy(update={"sources": sources})


def _crop_from_patch(patch: CropPatch | None) -> CropConfig | None:
    return None if patch is None else CropConfig(x=patch.x, y=patch.y, w=patch.size, h=patch.size)


def to_dict(settings: EffectiveSettings) -> dict:
    """The wire shape: {enabled, retry_count, sources, rules, map_tiles}. Never holds the tile key, and masks
    the credentials in stream URLs (`restore_masked_urls` reverses that on save)."""
    tiles = settings.map_tiles
    rotation = {} if settings.rotate_interval_s == DEFAULT_ROTATE_S else {
        "rotate_interval_s": settings.rotate_interval_s}
    activities = {"activities": [activity_to_dict(a) for a in settings.activities]} if settings.activities else {}
    seeded = {"weather_alerts_seeded": True} if settings.weather_alerts_seeded else {}
    seeded |= {"rain_seeded": True} if settings.rain_seeded else {}
    compact = {} if settings.compact_rotate_s == DEFAULT_COMPACT_ROTATE_S else {
        "compact_rotate_s": settings.compact_rotate_s}
    loc = settings.location
    location = {} if loc is None else {"location": {"lat": loc.lat, "lon": loc.lon, "tz": loc.tz}}
    weather = settings.weather
    weather_block = {} if weather.is_default else {"weather": {
        "provider": weather.provider, "key_set": weather.pirate_weather_key is not None,
        "key_hint": weather.key_hint}}
    calendars = {"calendars": list(settings.calendars)} if settings.calendars else {}
    native = {} if not settings.calendar_sources else {
        "calendar_sources": [source_to_wire(s) for s in settings.calendar_sources]}
    return {
        "enabled": settings.enabled,
        "retry_count": settings.retry.count,
        "sources": [_wire_source(s) for s in settings.sources],
        "rules": [rule_to_dict(r) for r in settings.rules],
        "map_tiles": {"url_template": tiles.url_template, "attribution": tiles.attribution,
                      "api_key_set": tiles.api_key is not None},
        "icon_storefront": settings.icon_storefront,
        **rotation,  # left out at its default, so settings saved before rotation keep their shape
        **activities,  # likewise left out while empty
        **seeded,  # and while false
        **compact,  # and at its default
        **location,  # and while unset
        **weather_block,  # and at its default
        **calendars,  # and while empty
        **native,  # likewise, so 0.2.0 can read the file until a native calendar is saved
    }


def _wire_source(source: Source) -> dict:
    data = source_to_dict(source)
    return {**data, "url": mask_url(data["url"])} if "url" in data else data


def to_file_dict(settings: EffectiveSettings) -> dict:
    """The settings-file shape: the wire shape plus the stored secrets. Never send it to a client."""
    data = to_dict(settings)
    data["sources"] = [source_to_dict(s) for s in settings.sources]
    tiles = settings.map_tiles
    data["map_tiles"] = {"url_template": tiles.url_template, "attribution": tiles.attribution,
                         "api_key": tiles.api_key}
    weather = settings.weather
    if not weather.is_default:
        data["weather"] = {"provider": weather.provider, "pirate_weather_key": weather.pirate_weather_key}
    if settings.calendar_sources:
        data["calendar_sources"] = [source_to_file(s) for s in settings.calendar_sources]
    return data


# ---- validation -------------------------------------------------------------------------------


def _crop_key(crop: CropConfig | None) -> tuple[int, int, int, int] | None:
    return None if crop is None else (crop.x, crop.y, crop.w, crop.h)


def _changed(patch: StreamSourcePatch, current: EffectiveSettings) -> bool:
    saved = None if patch.id is None else current.source(patch.id)
    crop = None if patch.crop is None else (patch.crop.x, patch.crop.y, patch.crop.size, patch.crop.size)
    if not isinstance(saved, StreamSource):
        return True
    return saved.video_key != patch.video_key or _crop_key(saved.crop) != crop


def _card_crop_changed(card_patch: CardSourcePatch, patch_id: str | None, current: EffectiveSettings) -> bool:
    saved = None if patch_id is None else current.source(patch_id)
    if not isinstance(saved, CardSource):
        return True
    return (saved.card.image_crop, saved.card.image_entity) != (card_patch.card.image_crop, card_patch.card.image_entity)


def needs_frame_size(patch: SettingsPatch, current: EffectiveSettings | None) -> frozenset[str]:
    """URLs of cropped sources whose URL or crop changed: only those are checked against a frame.

    `current=None` means persisted state being reloaded, not an edit, so nothing needs a frame.
    """
    if current is None:
        return frozenset()
    return frozenset(s.url for s in stream_patches(patch)
                     if s.url is not None and s.crop is not None and _changed(s, current))


def needs_picture_size(patch: SettingsPatch, current: EffectiveSettings | None) -> frozenset[str]:
    """Entity ids of the card pictures whose crop (or entity) changed and so must be checked against the
    picture's size. `current=None`: persisted state being reloaded, so none."""
    if current is None:
        return frozenset()
    cards = (s.card.image_entity for s in patch.sources
             if isinstance(s, CardSourcePatch) and s.card.image_crop is not None
             and s.card.image_entity is not None and _card_crop_changed(s, s.id, current))
    cameras = (s.camera_entity for s in stream_patches(patch)
               if s.camera_entity is not None and s.crop is not None and _changed(s, current))
    return frozenset((*cards, *cameras))


def stream_patches(patch: SettingsPatch) -> tuple[StreamSourcePatch, ...]:
    """The patch's stream sources; cards have no URL, crop or frame."""
    return tuple(s for s in patch.sources if isinstance(s, StreamSourcePatch))


def _check_url(url: str) -> str | None:
    if len(url) > MAX_URL_LENGTH or any(ch.isspace() or ord(ch) < 32 for ch in url):
        return "must be a single http(s) or rtsp(s) URL"
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return "must be a valid http(s) or rtsp(s) URL"
    if parts.scheme not in URL_SCHEMES:
        return "must be an http(s) or rtsp(s) URL"
    if not host:
        return "must have a host"
    return None


def _check_crop_fields(crop: CropPatch, prefix: str) -> dict[str, str]:
    errors: dict[str, str] = {}
    for name in ("x", "y"):
        value = getattr(crop, name)
        if value < 0:
            errors[f"{prefix}.{name}"] = "must not be negative"
        elif value % 2:
            errors[f"{prefix}.{name}"] = "must be even (4:2:0)"
    if crop.size <= 0:
        errors[f"{prefix}.size"] = "must be positive"
    elif crop.size % 2:
        errors[f"{prefix}.size"] = "must be even (4:2:0)"
    return errors


def _check_crop(src: StreamSourcePatch, prefix: str, cfg: Config, frame: FrameSize | None,
                needs_frame: bool) -> dict[str, str]:
    """A null crop is always allowed: a full-frame copy remux, output_size unused for that source."""
    crop = src.crop
    if crop is None:
        return {}
    if cfg.output_size is None:
        return {prefix: "a crop needs output_size in the director config"}
    return _check_crop_in_frame(crop, prefix, frame, needs_frame)


def _check_crop_in_frame(crop: CropPatch, prefix: str, frame: FrameSize | None, needs_frame: bool) -> dict[str, str]:
    """The crop's own fields, then that it fits a frame (unknown frames only matter when `needs_frame`)."""
    errors = _check_crop_fields(crop, prefix)
    if errors:
        return errors
    if frame is None:
        return {prefix: "frame size unknown: load the snapshot first"} if needs_frame else {}
    if crop.x + crop.size > frame.w or crop.y + crop.size > frame.h:
        return {prefix: f"must fit inside the {frame.w}x{frame.h} source frame"}
    return {}


def _check_card_crop(card: Card, prefix: str, frames: Mapping[str, FrameSize | tuple[int, int] | None],
                     wanted: frozenset[str]) -> dict[str, str]:
    """A card picture's crop, against the picture's size (`frames` is keyed by its entity id)."""
    if card.image_crop is None or card.image_entity is None:
        return {}
    raw_frame = frames.get(card.image_entity)
    frame = None if raw_frame is None else FrameSize(*raw_frame)
    return _check_crop_in_frame(card.image_crop, prefix, frame, card.image_entity in wanted)


def _assign_ids(
    items: tuple[SourcePatch, ...] | tuple[RulePatch, ...] | tuple[ActivityPatch, ...],
    known: frozenset[str] | None,
    reserved: frozenset[str],
    prefix: str,
    errors: dict[str, str],
    fallback: str | None = None,
) -> list[str]:
    """Keep given ids (checked against `known` when editing), slug new ones from their names."""
    given = [item.id for item in items if item.id is not None]
    taken = set(given) | set(known or ()) | reserved
    seen: set[str] = set()
    ids: list[str] = []
    for i, item in enumerate(items):
        if item.id is None:
            new_id = slugify(item.name, frozenset(taken), fallback=fallback or prefix.rstrip("s"))
            taken.add(new_id)
            ids.append(new_id)
            continue
        if item.id in seen:
            errors[f"{prefix}.{i}.id"] = "duplicate id"
        elif (item.id in reserved or item.id.startswith(HA_CALENDAR_PREFIX)
              or (known is not None and item.id not in known)):
            errors[f"{prefix}.{i}.id"] = "unknown id: send null for a new item"
        seen.add(item.id)
        ids.append(item.id)
    return ids


def _check_source_in_use(patch: SettingsPatch, current: EffectiveSettings | None) -> None:
    if current is None:
        return
    kept = {s.id for s in patch.sources if s.id is not None}
    for saved in current.sources:
        if saved.id in kept:
            continue
        users = tuple(r.name for r in patch.rules if r.source_id == saved.id)
        if users:
            raise SourceInUse(saved.id, users)


def _check_sources(patch: SettingsPatch, cfg: Config, frames: Mapping[str, FrameSize | tuple[int, int] | None],
                   current: EffectiveSettings | None, errors: dict[str, str],
                   defer_frames: bool = False, apple_tv_ids: frozenset[str] | None = None) -> list[Source]:
    known = None if current is None else frozenset(s.id for s in current.sources)
    ids = _assign_ids(patch.sources, known, frozenset({NEW_ID}), "sources", errors)
    wanted = frozenset() if defer_frames else needs_frame_size(patch, current) | needs_picture_size(patch, current)
    sources = []
    for i, (src, sid) in enumerate(zip(patch.sources, ids)):
        if isinstance(src, CardSourcePatch):
            event = src.card.event
            device_id = None if event is None or event.player is None else event.player.device_id
            if apple_tv_ids is not None and device_id is not None and device_id not in apple_tv_ids:
                errors[f"sources.{i}.card.event.player.device_id"] = UNKNOWN_APPLE_TV
            crop_errors = _check_card_crop(src.card, f"sources.{i}.card.image_crop", frames, wanted)
            errors.update(crop_errors)
            if not crop_errors:
                sources.append(CardSource(id=sid, name=src.name, kind="card", card=src.card, clock=src.clock))
            continue
        if isinstance(src, NowPlayingSourcePatch):
            device_id = src.now_playing.device_id
            if apple_tv_ids is not None and device_id is not None and device_id not in apple_tv_ids:
                errors[f"sources.{i}.now_playing.device_id"] = UNKNOWN_APPLE_TV
            sources.append(NowPlayingSource(id=sid, name=src.name, kind="now_playing", now_playing=src.now_playing,
                                          clock=src.clock))
            continue
        if src.url is not None and (msg := _check_url(src.url)):
            errors[f"sources.{i}.url"] = msg
        raw_frame = frames.get(src.video_key)
        frame = None if raw_frame is None else FrameSize(*raw_frame)
        crop_errors = _check_crop(src, f"sources.{i}.crop", cfg, frame, src.video_key in wanted)
        errors.update(crop_errors)
        if not crop_errors:
            sources.append(StreamSource(id=sid, name=src.name, url=src.url, camera_entity=src.camera_entity,
                                        crop=_crop_from_patch(src.crop), overlay=src.overlay,
                                        clock=src.clock, header_position=src.header_position))
    return sources


def default_map_tiles(cfg: Config) -> MapTiles:
    """The YAML's map tiles, else the spec defaults (CARTO Dark Matter). Never holds a key."""
    yaml_tiles, base = cfg.map_tiles, MapTiles()
    if yaml_tiles is None:
        return base
    return MapTiles(url_template=yaml_tiles.url_template or base.url_template,
                    attribution=base.attribution if yaml_tiles.attribution is None else yaml_tiles.attribution)


def _check_map_tiles(patch: SettingsPatch, cfg: Config, current: EffectiveSettings | None,
                     errors: dict[str, str]) -> MapTiles:
    kept = current.map_tiles if current is not None else default_map_tiles(cfg)
    tiles = patch.map_tiles
    if tiles is None:
        return kept
    checks = {"url_template": check_template(tiles.url_template),
              "attribution": check_attribution(tiles.attribution),
              "api_key": None if tiles.api_key is None else check_key(tiles.api_key)}
    errors.update({f"map_tiles.{name}": msg for name, msg in checks.items() if msg})
    key = kept.api_key if tiles.api_key is None else (tiles.api_key or None)
    return MapTiles(url_template=tiles.url_template, attribution=tiles.attribution.strip(), api_key=key)


def _check_location(patch: SettingsPatch, current: EffectiveSettings | None,
                    errors: dict[str, str]) -> LocationConfig | None:
    kept = current.location if current is not None else None
    if "location" not in patch.model_fields_set:
        return kept
    if patch.location is None:
        return None
    try:
        return LocationConfig(lat=patch.location.lat, lon=patch.location.lon, tz=patch.location.tz)
    except ValidationError as exc:
        errors.update({f"location.{name}": msg for name, msg in _fields(exc).items()})
        return kept


def _check_weather(patch: SettingsPatch, current: EffectiveSettings | None) -> WeatherSettings:
    kept = current.weather if current is not None else WeatherSettings()
    weather = patch.weather
    if weather is None:
        return kept
    key = kept.pirate_weather_key if weather.pirate_weather_key is None else (weather.pirate_weather_key or None)
    return WeatherSettings(provider=weather.provider or kept.provider, pirate_weather_key=key)


def _check_storefront(patch: SettingsPatch, current: EffectiveSettings | None, errors: dict[str, str]) -> str:
    kept = current.icon_storefront if current is not None else DEFAULT_STOREFRONT
    if patch.icon_storefront is None:
        return kept
    if not STOREFRONT.fullmatch(patch.icon_storefront):
        errors["icon_storefront"] = STOREFRONT_HELP
    return patch.icon_storefront


def _check_rotate_interval(patch: SettingsPatch, current: EffectiveSettings | None,
                           errors: dict[str, str]) -> int:
    kept = current.rotate_interval_s if current is not None else DEFAULT_ROTATE_S
    seconds, minutes = patch.rotate_interval_s, patch.rotate_interval_min
    if seconds is not None and minutes is not None:
        errors["rotate_interval_s"] = "send rotate_interval_s or the legacy rotate_interval_min, not both"
        return kept
    if minutes is not None:
        if not 1 <= minutes <= MAX_ROTATE_MIN:
            errors["rotate_interval_min"] = f"must be between 1 and {MAX_ROTATE_MIN}"
        return minutes * 60
    if seconds is None:
        return kept
    if not MIN_ROTATE_S <= seconds <= MAX_ROTATE_S:
        errors["rotate_interval_s"] = f"must be between {MIN_ROTATE_S} and {MAX_ROTATE_S}"
    return seconds


def _check_compact_rotate(patch: SettingsPatch, current: EffectiveSettings | None,
                           errors: dict[str, str]) -> int:
    kept = current.compact_rotate_s if current is not None else DEFAULT_COMPACT_ROTATE_S
    seconds = patch.compact_rotate_s
    if seconds is None:
        return kept
    if not MIN_COMPACT_ROTATE_S <= seconds <= MAX_COMPACT_ROTATE_S:
        errors["compact_rotate_s"] = f"must be between {MIN_COMPACT_ROTATE_S} and {MAX_COMPACT_ROTATE_S}"
    return seconds


def _check_rules(patch: SettingsPatch, source_ids: frozenset[str], current: EffectiveSettings | None,
                 errors: dict[str, str], apple_tv_ids: frozenset[str] | None = None) -> list[Rule]:
    known = None if current is None else frozenset(r.id for r in current.rules)
    ids = _assign_ids(patch.rules, known, frozenset({MANUAL_RULE_ID, NEW_ID}), "rules", errors)
    rules = []
    for i, (rule, rid) in enumerate(zip(patch.rules, ids)):
        trigger = rule.trigger
        if (isinstance(trigger, NowPlayingTrigger) and apple_tv_ids is not None and trigger.device_id is not None
                and trigger.device_id not in apple_tv_ids):
            errors[f"rules.{i}.trigger.device_id"] = UNKNOWN_APPLE_TV
        if rule.source_id not in source_ids:
            errors[f"rules.{i}.source_id"] = "unknown source: save the source first"
            continue
        rules.append(Rule(id=rid, **rule.model_dump(exclude={"id"}, round_trip=True)))
    return rules


def _check_activities(patch: SettingsPatch, current: EffectiveSettings | None,
                      errors: dict[str, str]) -> tuple[Activity, ...]:
    if patch.activities is None:
        return () if current is None else current.activities
    if len(patch.activities) > MAX_ACTIVITIES:
        errors["activities"] = f"at most {MAX_ACTIVITIES} activities"
        return ()
    known = None if current is None else frozenset(a.id for a in current.activities)
    ids = _assign_ids(patch.activities, known, frozenset({NEW_ID}), "activities", errors)
    return tuple(Activity(id=aid, **a.model_dump(exclude={"id"}, round_trip=True))
                 for a, aid in zip(patch.activities, ids))


def _check_calendars(patch: SettingsPatch, current: EffectiveSettings | None,
                     errors: dict[str, str]) -> tuple[str, ...]:
    if patch.calendars is None:
        return () if current is None else current.calendars
    if len(patch.calendars) > MAX_CALENDARS:
        errors["calendars"] = LIMIT_HELP
        return ()
    for i, entity in enumerate(patch.calendars):
        if not CALENDAR_ENTITY.fullmatch(entity):
            errors[f"calendars.{i}"] = "must be a calendar entity, like calendar.family"
        elif entity in patch.calendars[:i]:
            errors[f"calendars.{i}"] = "already listed"
    return patch.calendars


def _check_calendar_sources(patch: SettingsPatch, current: EffectiveSettings | None,
                            errors: dict[str, str]) -> tuple[CalendarSourceConfig, ...]:
    saved = () if current is None else current.calendar_sources
    if patch.calendar_sources is None:
        return saved
    if len(patch.calendar_sources) > MAX_CALENDARS:
        errors["calendar_sources"] = LIMIT_HELP
        return ()
    known = None if current is None else frozenset(s.id for s in saved)
    ids = _assign_ids(patch.calendar_sources, known, frozenset({NEW_ID}), "calendar_sources", errors,
                      fallback="calendar")
    return check_calendar_sources(patch.calendar_sources, ids, saved, errors)


def validate(
    patch: SettingsPatch,
    cfg: Config,
    frames: Mapping[str, FrameSize | tuple[int, int] | None],
    current: EffectiveSettings | None,
    defer_frames: bool = False,
    apple_tv_ids: frozenset[str] | None = None,
) -> EffectiveSettings:
    """Cross-item checks on a parsed patch; collect every problem into one SettingsInvalid.

    `frames` maps a stream's URL or camera entity, or a card picture's entity id, to its known size. Raises SourceInUse (a 409, not a
    field error) when the patch drops a saved source that its own rules still use.
    `defer_frames` skips only the "frame size unknown" check, for a cheap pass before probing.
    `apple_tv_ids` are the paired Apple TVs a Now Playing source or trigger may name; None
    (reloading persisted settings) skips that check, so a lost library never drops the settings.
    """
    _check_source_in_use(patch, current)
    errors: dict[str, str] = {}
    if not 0 <= patch.retry_count <= MAX_RETRY_COUNT:
        errors["retry_count"] = f"must be between 0 and {MAX_RETRY_COUNT}"
    if len(patch.sources) > MAX_SOURCES:
        errors["sources"] = f"at most {MAX_SOURCES} sources"
    if len(patch.rules) > MAX_RULES:
        errors["rules"] = f"at most {MAX_RULES} rules"
    if errors.keys() & {"sources", "rules"}:
        raise SettingsInvalid(errors)
    sources = _check_sources(patch, cfg, frames, current, errors, defer_frames, apple_tv_ids)
    source_ids = frozenset(s.id for s in patch.sources if s.id is not None) | frozenset(s.id for s in sources)
    rules = _check_rules(patch, source_ids, current, errors, apple_tv_ids)
    map_tiles = _check_map_tiles(patch, cfg, current, errors)
    storefront = _check_storefront(patch, current, errors)
    rotate_interval_s = _check_rotate_interval(patch, current, errors)
    activities = _check_activities(patch, current, errors)
    compact_rotate_s = _check_compact_rotate(patch, current, errors)
    location = _check_location(patch, current, errors)
    weather = _check_weather(patch, current)
    calendars = _check_calendars(patch, current, errors)
    calendar_sources = _check_calendar_sources(patch, current, errors)
    if len(calendars) + count_calendars(calendar_sources) > MAX_CALENDARS:  # one limit across every kind
        errors.setdefault("calendars" if patch.calendar_sources is None else "calendar_sources", LIMIT_HELP)
    seeded = current.weather_alerts_seeded if current is not None else False
    if patch.weather_alerts_seeded is not None:
        seeded = patch.weather_alerts_seeded
    rain_seeded = current.rain_seeded if current is not None else False
    if patch.rain_seeded is not None:
        rain_seeded = patch.rain_seeded
    if errors:
        raise SettingsInvalid(errors)
    return EffectiveSettings(
        enabled=patch.enabled,
        retry=RetryConfig(count=patch.retry_count, delays_s=cfg.retry.delays_s),
        sources=tuple(sources),
        rules=tuple(rules),
        map_tiles=map_tiles,
        icon_storefront=storefront,
        rotate_interval_s=rotate_interval_s,
        activities=activities,
        weather_alerts_seeded=seeded,
        rain_seeded=rain_seeded,
        compact_rotate_s=compact_rotate_s,
        location=location,
        weather=weather,
        calendars=calendars,
        calendar_sources=calendar_sources,
    )


# ---- defaults and migration -------------------------------------------------------------------


def _clamp(value: int) -> int:
    return max(-MAX_OFFSET_MIN, min(MAX_OFFSET_MIN, value))


def _migrated_rule(before_min: int, after_min: int) -> tuple[Rule, ...]:
    start, end = _clamp(-before_min), _clamp(after_min)
    if start >= end:  # an empty v1 window never played; there is nothing to carry over
        return ()
    trigger = SunTrigger(type="sun", event="sunset", start_offset_min=start, end_offset_min=end)
    return (Rule(id=MIGRATED_RULE_ID, name=MIGRATED_RULE_NAME, enabled=True,
                 source_id=MIGRATED_SOURCE_ID, trigger=trigger, active_hours=None),)


def _squared(crop: CropConfig | None) -> CropConfig | None:
    """`crop` as the square of its shorter side, centred in it (offsets snapped to even pixels). Every stream is
    scaled to a square, so a non-square YAML crop would otherwise stretch. The result lies inside `crop`."""
    if crop is None or crop.w == crop.h:
        return crop
    side = min(crop.w, crop.h)
    even = lambda n: n - n % 2  # noqa: E731
    return CropConfig(x=crop.x + even((crop.w - side) // 2), y=crop.y + even((crop.h - side) // 2), w=side, h=side)


def from_config(cfg: Config) -> EffectiveSettings:
    """The YAML's single source and sunset window, as one source and one 'Golden hour' rule.

    Without a `source_url` there is no camera to seed: no source and no rule."""
    if cfg.source_url is None:
        return EffectiveSettings(enabled=True, retry=cfg.retry, sources=(), rules=(),
                                 map_tiles=default_map_tiles(cfg))
    return EffectiveSettings(
        enabled=True,
        retry=cfg.retry,
        sources=(StreamSource(id=MIGRATED_SOURCE_ID, name=MIGRATED_SOURCE_NAME, url=cfg.source_url,
                              crop=_squared(cfg.crop)),),
        rules=_migrated_rule(cfg.window.before_min, cfg.window.after_min),
        map_tiles=default_map_tiles(cfg),
    )


def migrate_v1(raw: object, cfg: Config) -> EffectiveSettings:
    """A schema-1 `settings` object as v2, checked exactly like a v2 file. Raises SettingsInvalid."""
    try:
        v1 = SettingsPatchV1.model_validate(raw)
    except ValidationError as exc:
        raise SettingsInvalid(_fields(exc)) from None
    rules = _migrated_rule(v1.window.before_min, v1.window.after_min)
    if not rules:
        raise SettingsInvalid({"window": "empty: the window must last longer than zero minutes"})
    v2 = {
        "enabled": v1.enabled,
        "retry_count": v1.retry_count,
        "sources": [{"id": MIGRATED_SOURCE_ID, "name": MIGRATED_SOURCE_NAME, "url": v1.source_url,
                     "crop": None if v1.crop is None else v1.crop.model_dump()}],
        "rules": [rule_to_dict(r) for r in rules],
    }
    return validate(parse_patch(v2), cfg, {}, None)
