"""The hub's players as virtual entities for the activity board: `now_playing.atv_<id>` and
`now_playing.ha_<player>` (see `director.now_playing_ids`).

An entity's state is what the player is doing (`playing`, `paused`, `stopped`, `idle`), or `disconnected` while its
link is down. Seeking and loading read as `playing`, as the Now Playing card treats them, so the island does not
blink out when someone scrubs. The attributes are the item (title, artist, album, series, season, episode), its clock
(`position` sampled at `updated_at`, `duration`) and the pictures (`artwork`, `icon`).

The pictures are read from the hub, whose caches are loop-only. `entity` runs on render threads too, so it never
touches the hub's pictures: they are fetched on the loop (when a listener attaches, and on each hub notification, which
is how artwork arriving is announced) into small caches that `entity` only reads. Each picture is an `Art` that
compares by its key, so an unchanged player reads equal and the header's key holds still.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping
from types import MappingProxyType
from dataclasses import dataclass, field
from typing import Protocol

from PIL import Image, ImageChops, ImageDraw

from director.activities.art_tint import Rgb, art_tint
from director.activities.board import Remove
from director.activities.model import activity_player
from director.card.np_layout import SHOWN
from director.ha import EntityData
from director.now_playing_ids import parse_now_playing_id
from director.now_playing_state import NpState

THUMB = 128  # a thumbnail's side: the island draws it at about 120 px
CAPACITY = 16
CORNER = 0.22  # the tile's corner radius, as a share of its side
DISCONNECTED = "disconnected"
IDLE = "idle"
ITEM_FIELDS = ("title", "artist", "album", "series", "season", "episode", "position", "duration", "updated_at",
               "app_id", "app_name", "media_type")


class HubLike(Protocol):
    def snapshot(self) -> Mapping[str, NpState]: ...

    def state(self, key: str) -> NpState | None: ...

    def artwork(self, key: str) -> Image.Image | None: ...

    def name(self, key: str) -> str | None: ...

    def add_listener(self, listener: Callable[[str], None]) -> Callable[[], None]: ...


@dataclass(frozen=True)
class Art:
    """A square thumbnail. Equal when the `key` is: the picture behind one key never changes."""

    key: str
    pixels: Image.Image = field(compare=False, hash=False, repr=False)
    tint: Rgb | None = field(default=None, compare=False, hash=False, repr=False)  # the cover's accent, if it has one


def _rounded() -> Image.Image:
    """The tile's corner mask, drawn at 4x and shrunk so the edge is smooth."""
    big = Image.new("L", (THUMB * 4,) * 2, 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, THUMB * 4 - 1, THUMB * 4 - 1), radius=THUMB * 4 * CORNER, fill=255)
    return big.resize((THUMB, THUMB), Image.LANCZOS)


def _square(image: Image.Image) -> Image.Image:
    """The picture's middle as a THUMB square with rounded corners."""
    side = min(image.size)
    left, top = (image.width - side) // 2, (image.height - side) // 2
    thumb = image.convert("RGBA").crop((left, top, left + side, top + side)).resize((THUMB, THUMB), Image.LANCZOS)
    thumb.putalpha(ImageChops.multiply(thumb.getchannel("A"), _rounded()))
    return thumb


class _Thumbs:
    """A small LRU of thumbnails by key, safe to read from any thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held: OrderedDict[str, Art] = OrderedDict()

    def get(self, key: str) -> Art | None:
        with self._lock:
            return self._held.get(key)

    def put(self, slot: str, art: Art) -> None:
        with self._lock:
            self._held[slot] = art
            self._held.move_to_end(slot)
            while len(self._held) > CAPACITY:
                self._held.popitem(last=False)


class NowPlayingEntities:
    """`ListenableHa`'s `entity` and `add_listener` over a `NowPlayingHub`. `icon_for` (a loop-only app icon
    source, `IconSource`) supplies the fallback when an item has no artwork."""

    def __init__(self, hub: HubLike, icon_for: Callable[[str | None], Image.Image | None] | None = None) -> None:
        self._hub = hub
        self._icon_for = icon_for
        self._art = _Thumbs()
        self._icons = _Thumbs()
        self._icon_source: dict[str, Image.Image] = {}  # app id -> the icon it was last thumbnailed from
        self._icon_version = 0

    # ---- the board's side (any thread) ------------------------------------------------------------

    def entity(self, entity_id: str) -> EntityData | None:
        key = self._key(entity_id)
        state = None if key is None else self._hub.state(key)
        if key is None or state is None:
            return None
        attributes = {name: getattr(state, name) for name in ITEM_FIELDS}
        artwork = None if state.artwork_hash is None else self._art.get(state.artwork_hash)
        attributes.update(friendly_name=self._hub.name(key) or key, artwork_hash=state.artwork_hash,
                          artwork=artwork, tint=None if artwork is None else artwork.tint,
                          icon=None if state.app_id is None else self._icons.get(state.app_id))
        return EntityData(_state_of(state), MappingProxyType(attributes))

    def add_listener(self, listener: Callable[[], None]) -> Remove:
        """Call `listener` when any player changes. Runs on the loop, so it also reads the pictures."""
        self._warm_all()

        def changed(key: str) -> None:
            self._warm(key)
            listener()

        return self._hub.add_listener(changed)

    # ---- the loop's side --------------------------------------------------------------------------

    def _key(self, entity_id: str) -> str | None:
        """The hub's key for a built-in id: an Apple TV's slug (found by its underscored form) or an HA entity id."""
        parsed = parse_now_playing_id(entity_id)
        if parsed is None:
            return None
        kind, name = parsed
        if kind == "ha":
            return activity_player(entity_id)
        return next((k for k in self._hub.snapshot() if "." not in k and k.replace("-", "_") == name), None)

    def _warm_all(self) -> None:
        for key in tuple(self._hub.snapshot()):
            self._warm(key)

    def _warm(self, key: str) -> None:
        state = self._hub.state(key)
        if state is None:
            return
        if state.artwork_hash is not None and self._art.get(state.artwork_hash) is None:
            image = self._hub.artwork(key)
            if image is not None:
                thumb = _square(image)
                self._art.put(state.artwork_hash, Art(state.artwork_hash, thumb, art_tint(thumb)))
        if state.app_id is not None and self._icon_for is not None:
            self._warm_icon(state.app_id)

    def _warm_icon(self, app_id: str) -> None:
        icon = self._icon_for(app_id)
        if icon is None or self._icon_source.get(app_id) is icon:
            return
        self._icon_version += 1
        self._icon_source[app_id] = icon
        self._icons.put(app_id, Art(f"{app_id}#{self._icon_version}", _square(icon)))


def _state_of(state: NpState) -> str:
    if state.status != "connected":
        return DISCONNECTED
    paused = SHOWN.get(state.play_state)
    if paused is not None:
        return "paused" if paused else "playing"
    return IDLE if state.play_state == "unknown" else state.play_state
