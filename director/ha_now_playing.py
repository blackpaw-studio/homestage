"""Now Playing from Home Assistant media players, and the hub that serves both backends.

`HaNowPlaying` keeps one `NpState` per HA media player that a Now Playing source or rule
names. HA's websocket updates (state and attribute diffs, connect and disconnect) drive it:
no polling. Each update is mapped by `ha_media.to_event` and folded by the shared reducer, so
a play-state, app or status change wakes the runner and anything the card shows redraws it.
Artwork is fetched in the background when the player's picture changes; rendering only reads
what has arrived. The apps seen playing on each player are kept in memory, capped.

`NowPlayingHub` presents the Apple TV service and this provider as one: keys with a dot are
HA entity ids, the rest Apple TV slugs (slugs have no dots, so they never collide).
"""

from __future__ import annotations

import asyncio
import itertools
import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Protocol

from PIL import Image

from director.app_icons import upload_only
from director.clock import Clock
from director.ha import EntityData
from director.ha_media import app_key, app_label, to_event
from director.now_playing_state import ArtworkLoaded, Event, NpState, reduce

_LOGGER = logging.getLogger(__name__)

MAX_SEEN_APPS = 20  # apps remembered per player, newest last
ART_RETRY_S = 60.0  # a failed artwork fetch is tried again this long after, while the picture stays
Listener = Callable[[str], None]


class HaLike(Protocol):
    @property
    def connected(self) -> bool: ...

    def entity(self, entity_id: str) -> EntityData | None: ...

    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]: ...


class MediaArtLike(Protocol):
    async def get(self, entity_id: str, picture: str) -> Image.Image | None: ...


class NowPlayingLike(Protocol):
    def snapshot(self) -> dict[str, NpState]: ...

    def state(self, key: str) -> NpState | None: ...

    def artwork(self, key: str) -> Image.Image | None: ...

    def name(self, key: str) -> str | None: ...

    def add_listener(self, listener: Listener) -> Callable[[], None]: ...


class HaNowPlaying:
    def __init__(self, ha: HaLike, art: MediaArtLike, clock: Clock, on_change: Callable[[], None],
                 players: Callable[[], frozenset[str]], on_app: Callable[[str], None] | None = None) -> None:
        self._ha = ha
        self._art = art
        self._clock = clock
        self._on_change = on_change
        self._players = players
        self._on_app = on_app  # a bundle id seen playing (the icon resolver prefetches its icon)
        self._states: dict[str, NpState] = {}
        self._artwork: dict[str, tuple[str, Image.Image]] = {}  # entity -> (picture, image)
        self._art_inflight: set[tuple[str, str]] = set()
        self._apps: dict[str, tuple[tuple[str, str], ...]] = {}
        self._listeners: dict[int, Listener] = {}
        self._keys = itertools.count()
        self._background: set[asyncio.Task] = set()
        self._remove_ha_listener: Callable[[], None] | None = None

    # ---- read side ------------------------------------------------------------------------------

    def snapshot(self) -> dict[str, NpState]:
        """Every configured player's state, by entity id."""
        return {e: self._states.get(e, NpState()) for e in sorted(self._players())}

    def state(self, entity_id: str) -> NpState | None:
        if entity_id not in self._players():
            return None
        return self._states.get(entity_id, NpState())

    def artwork(self, entity_id: str) -> Image.Image | None:
        """The current item's artwork, once fetched (shared: callers must not modify it)."""
        state, held = self._states.get(entity_id), self._artwork.get(entity_id)
        if state is None or held is None or held[0] != state.artwork_hash:
            return None
        return held[1]

    def name(self, entity_id: str) -> str | None:
        """The player's friendly name in HA, else its entity id."""
        data = self._ha.entity(entity_id)
        friendly = data.attributes.get("friendly_name") if data is not None else None
        return friendly if isinstance(friendly, str) and friendly.strip() else entity_id

    def apps(self, entity_id: str) -> list[tuple[str, str]] | None:
        """(app key, app name) seen playing on a configured player, newest last; None if not configured."""
        if entity_id not in self._players():
            return None
        return list(self._apps.get(entity_id, ()))

    def players(self) -> dict[str, str]:
        """{ha.<object_id>: name} for the configured players HA knows: what app icons can be uploaded for."""
        return {app_key(e, {}): self.name(e) or e for e in sorted(self._players()) if self._ha.entity(e) is not None}

    def add_listener(self, listener: Listener) -> Callable[[], None]:
        key = next(self._keys)
        self._listeners[key] = listener
        return lambda: self._listeners.pop(key, None) and None

    # ---- lifecycle ------------------------------------------------------------------------------

    def start(self) -> None:
        if self._remove_ha_listener is None:
            self._remove_ha_listener = self._ha.add_listener(self._refresh)
        self.reconcile()

    async def run(self) -> None:
        """Follow HA until cancelled (alongside the HA client)."""
        self.start()
        try:
            await asyncio.Event().wait()
        finally:
            await self.close()

    async def close(self) -> None:
        if self._remove_ha_listener is not None:
            self._remove_ha_listener()
            self._remove_ha_listener = None
        tasks = list(self._background)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._background.clear()

    def reconcile(self) -> None:
        """Match the players to the settings: drop removed ones and read every configured one now."""
        wanted = self._players()
        for entity_id in [e for e in self._states if e not in wanted]:
            self._states.pop(entity_id, None)
            self._artwork.pop(entity_id, None)
            self._apps.pop(entity_id, None)
            self._notify(entity_id)
        self._refresh()

    def _refresh(self) -> None:
        for entity_id in sorted(self._players()):
            event = to_event(entity_id, self._ha.entity(entity_id), self._ha.connected, self._clock.now())
            self._apply(entity_id, event)

    # ---- state ------------------------------------------------------------------------------------

    def _apply(self, entity_id: str, event: Event) -> None:
        old = self._states.get(entity_id, NpState())
        new, changed = reduce(old, event, {})
        self._states[entity_id] = new
        # A rule can match an HA player's app name, and a player without a bundle id keeps one app
        # key whatever it plays (a Sonos switching from TV to Spotify), so a new name wakes too.
        wake = changed.wake or (new.status == "connected" and new.app_name != old.app_name)
        if new.playing and new.app_id:
            self._note_app(entity_id, new)
        self._want_artwork(entity_id, new)
        if wake:
            self._on_change()
        if changed.render:
            self._notify(entity_id)

    def _note_app(self, entity_id: str, state: NpState) -> None:
        seen = (state.app_id or "", state.app_name or "")
        apps = self._apps.get(entity_id, ())
        if apps and apps[-1] == seen:
            return
        self._apps[entity_id] = (*(a for a in apps if a != seen), seen)[-MAX_SEEN_APPS:]
        if self._on_app is not None and state.app_id and not upload_only(state.app_id):
            try:
                self._on_app(state.app_id)
            except Exception as exc:  # noqa: BLE001 - an icon prefetch must never break the player
                _LOGGER.error("app seen callback failed: %s", type(exc).__name__)

    def _notify(self, entity_id: str) -> None:
        for listener in tuple(self._listeners.values()):
            try:
                listener(entity_id)
            except Exception as exc:  # noqa: BLE001 - one listener must not break the others
                _LOGGER.error("now playing listener failed: %s", type(exc).__name__)

    # ---- artwork ----------------------------------------------------------------------------------

    def _want_artwork(self, entity_id: str, state: NpState) -> None:
        picture = state.artwork_hash
        held = self._artwork.get(entity_id)
        if picture is None or (held is not None and held[0] == picture) or (entity_id, picture) in self._art_inflight:
            return
        self._art_inflight.add((entity_id, picture))
        self._spawn(self._fetch_artwork(entity_id, picture))

    async def _fetch_artwork(self, entity_id: str, picture: str) -> None:
        """Fetch until it arrives, every ART_RETRY_S, for as long as the player shows this picture."""
        try:
            while True:
                image = await self._art.get(entity_id, picture)
                if image is not None or not self._shows(entity_id, picture):
                    break
                await self._clock.sleep(ART_RETRY_S)
                if not self._shows(entity_id, picture):
                    return
        finally:
            self._art_inflight.discard((entity_id, picture))
        if image is None or not self._shows(entity_id, picture):
            return
        self._artwork[entity_id] = (picture, image)
        self._apply(entity_id, ArtworkLoaded(picture))

    def _shows(self, entity_id: str, picture: str) -> bool:
        state = self._states.get(entity_id)
        return state is not None and state.artwork_hash == picture

    def _spawn(self, coro: Awaitable[None]) -> None:
        task = asyncio.ensure_future(coro)
        self._background.add(task)
        task.add_done_callback(self._background_done)

    def _background_done(self, task: asyncio.Task) -> None:
        self._background.discard(task)
        if not task.cancelled() and task.exception() is not None:
            _LOGGER.error("media player artwork task failed: %s", type(task.exception()).__name__)


def is_ha_player(key: str) -> bool:
    """An HA entity id (it has a dot) rather than an Apple TV slug."""
    return "." in key


class NowPlayingHub:
    """The Apple TV service and the HA provider as one Now Playing source, routed by key."""

    def __init__(self, apple_tv: NowPlayingLike, ha: NowPlayingLike) -> None:
        self._apple_tv = apple_tv
        self._ha = ha

    def _for(self, key: str) -> NowPlayingLike:
        return self._ha if is_ha_player(key) else self._apple_tv

    def snapshot(self) -> Mapping[str, NpState]:
        return {**self._apple_tv.snapshot(), **self._ha.snapshot()}

    def state(self, key: str) -> NpState | None:
        return self._for(key).state(key)

    def artwork(self, key: str) -> Image.Image | None:
        return self._for(key).artwork(key)

    def name(self, key: str) -> str | None:
        return self._for(key).name(key)

    def add_listener(self, listener: Listener) -> Callable[[], None]:
        removers = (self._apple_tv.add_listener(listener), self._ha.add_listener(listener))

        def remove() -> None:
            for r in removers:
                r()

        return remove
