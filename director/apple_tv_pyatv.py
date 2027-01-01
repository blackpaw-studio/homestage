"""The Apple TV pyatv boundary: find Apple TVs, pair AirPlay or Companion, and read what's playing.

pyatv's `scan`, `pair` and `connect` are injected so tests fake them. Pairing and connecting
rescan the device's stored address by unicast (plan N3), falling back to a multicast scan when
unicast finds nothing (an Apple TV on another subnet), for fresh AirPlay and Companion service
records. A link is only handed out if its metadata comes from MRP (over AirPlay): from a partial
record pyatv can "connect" without a socket, read idle forever and never report a loss. Errors become `NeedsRepair` (credentials rejected), `Unreachable` or `Refused`,
carrying no pyatv text. Nothing here writes AIRPLAY_CLIENT_NAME (plan W3): pairing reads the name the receiver set.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from pyatv import exceptions as pyatv_exc

from director.apple_tv_stale_pause import read_stale_pause
from director.apple_tv_store import AppleTv, AppleTvCreds
from director.config import DEFAULT_CLIENT_NAME
from director.now_playing_state import Sample
from director.pyatv_pairing import UNREACHABLE, PairingHandle, open_pairing
from director.sender import CLIENT_NAME_ENV

_LOGGER = logging.getLogger(__name__)

DISCOVER_TIMEOUT_S = 4
ARTWORK_WIDTH = 1088  # the card's size: the largest the artwork is ever drawn

ScanFn = Callable[..., Awaitable[list[Any]]]
PairFn = Callable[..., Awaitable[Any]]
ConnectFn = Callable[..., Awaitable[Any]]

_AUTH = (pyatv_exc.AuthenticationError, pyatv_exc.InvalidCredentialsError, pyatv_exc.NoCredentialsError)
_UNREACHABLE = (*UNREACHABLE, pyatv_exc.OperationTimeoutError, TimeoutError)


class LinkError(Exception):
    kind = "refused"

    def __init__(self) -> None:
        super().__init__(self.kind)


class NeedsRepair(LinkError):
    """The Apple TV rejected the credentials: pair it again."""

    kind = "needs_repair"


class Unreachable(LinkError):
    """Asleep, off, or not at its address."""

    kind = "unreachable"


class Refused(LinkError):
    """Anything else pyatv raised."""

    kind = "refused"


def link_error(exc: BaseException) -> LinkError:
    """The kind of a pyatv failure; its message text is dropped (it can hold pairing material)."""
    if isinstance(exc, LinkError):
        return exc
    if isinstance(exc, _AUTH):
        return NeedsRepair()
    if isinstance(exc, _UNREACHABLE):
        return Unreachable()
    return Refused()


@dataclass(frozen=True)
class FoundAppleTv:
    name: str
    model: str | None
    ip: str
    identifiers: tuple[str, ...]
    companion: bool  # it offers a Companion service (the app list)
    added: bool = False  # already in the library (set by the setup controller)

    @property
    def id(self) -> str:
        """The discovery id: pyatv's main identifier."""
        return self.identifiers[0]


def _protocols() -> Any:
    from pyatv.const import Protocol

    return Protocol


def _is_tvos(config: Any) -> bool:
    from pyatv.const import OperatingSystem

    return getattr(config.device_info, "operating_system", None) == OperatingSystem.TvOS


def _found(config: Any) -> FoundAppleTv | None:
    if not _is_tvos(config) or not config.identifier:
        return None
    ids = tuple(dict.fromkeys(str(i) for i in (config.identifier, *(config.all_identifiers or ())) if i))
    model = getattr(config.device_info, "model_str", None)
    companion = config.get_service(_protocols().Companion) is not None
    return FoundAppleTv(str(config.name), str(model) if model else None, str(config.address), ids, companion)


def _offers_airplay(config: Any) -> bool:
    return config.get_service(_protocols().AirPlay) is not None


def _services(config: Any) -> str:
    return ", ".join(sorted(s.protocol.name for s in config.services)) or "none"


def _serves_mrp(atv: Any) -> bool:
    """Whether MRP answers metadata. Without its tunnel pyatv lets another protocol (RAOP) answer."""
    try:
        return atv.metadata.main_protocol == _protocols().MRP
    except Exception:  # noqa: BLE001 - pyatv blocks a device that already closed itself
        return False


def _text(value: Any) -> str | None:
    return str(value) if value not in (None, "") else None


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _seconds(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


MEDIA_TYPES = {"Music": "music", "Video": "video", "TV": "tv"}  # pyatv MediaType names; Unknown is None


def sample_of(playing: Any, metadata: Any, now: float) -> Sample:
    """A Sample from pyatv's Playing and the metadata's current app and artwork id.

    "paused" is overridden when the player has moved on since that pause (`now` is Unix time).
    """
    try:
        app = metadata.app
    except Exception:  # noqa: BLE001 - NotSupportedError when nothing plays
        app = None
    try:
        artwork_id = _text(metadata.artwork_id)
    except Exception:  # noqa: BLE001 - NotSupportedError on some protocols
        artwork_id = None
    state = getattr(playing.device_state, "name", "unknown").lower()
    duration = _seconds(playing.total_time)
    position = _seconds(playing.position)
    if state == "paused" and (stale := read_stale_pause(metadata, now)) is not None:
        state, position = "playing", stale
    return Sample(
        play_state=state,
        app_id=_text(getattr(app, "identifier", None)),
        app_name=_text(getattr(app, "name", None)),
        title=_text(playing.title), artist=_text(playing.artist), album=_text(playing.album),
        series=_text(playing.series_name), season=_int(playing.season_number), episode=_int(playing.episode_number),
        position=position, duration=duration or None,
        artwork_id=artwork_id or _text(getattr(playing, "hash", None)),
        media_type=MEDIA_TYPES.get(getattr(getattr(playing, "media_type", None), "name", "")),
    )


class AppleTvLink:
    """One live connection: push updates, polls, artwork and the app list."""

    def __init__(self, atv: Any, now: Callable[[], float] = time.time) -> None:
        self._atv = atv
        self._now = now
        self._closing = False
        self._lost_reported = False
        self._on_lost: Callable[[LinkError], None] | None = None
        self._listener: object | None = None

    def start(self, on_sample: Callable[[Sample], None], on_lost: Callable[[LinkError], None]) -> None:
        """Deliver push updates to `on_sample`; report a lost connection once to `on_lost`."""
        link, atv = self, self._atv
        self._on_lost = on_lost

        class _Listener:
            def playstatus_update(self, _updater: Any, playstatus: Any) -> None:
                on_sample(sample_of(playstatus, atv.metadata, link._now()))

            def playstatus_error(self, _updater: Any, exception: Exception) -> None:
                _LOGGER.info("Apple TV push update failed: %s", type(exception).__name__)

            def connection_lost(self, exception: Exception) -> None:
                link._lost(exception)

            def connection_closed(self) -> None:
                link._lost(None)

        listener = _Listener()
        self._listener = listener  # pyatv keeps only a weak reference: without this nothing is ever reported
        try:
            atv.listener = listener
            atv.push_updater.listener = listener
            atv.push_updater.start()
        except Exception as exc:  # noqa: BLE001 - it dropped while connecting: pyatv then blocks every call
            self._lost(exc)

    def _lost(self, exc: BaseException | None) -> None:
        if self._closing or self._lost_reported or self._on_lost is None:
            return
        self._lost_reported = True
        _LOGGER.info("Apple TV connection lost: %s", type(exc).__name__ if exc is not None else "closed")
        self._on_lost(Unreachable() if exc is None else link_error(exc))

    async def poll(self) -> Sample:
        try:
            playing = await self._atv.metadata.playing()
        except Exception as exc:  # noqa: BLE001 - mapped; pyatv text dropped
            raise link_error(exc) from None
        return sample_of(playing, self._atv.metadata, self._now())

    async def artwork(self) -> bytes | None:
        try:
            art = await self._atv.metadata.artwork(width=ARTWORK_WIDTH)
        except Exception as exc:  # noqa: BLE001
            raise link_error(exc) from None
        data = getattr(art, "bytes", None)
        return bytes(data) if data else None

    async def app_list(self) -> list[tuple[str, str]]:
        try:
            apps = await self._atv.apps.app_list()
        except Exception as exc:  # noqa: BLE001
            raise link_error(exc) from None
        return [(str(a.identifier), str(a.name or a.identifier)) for a in apps if a.identifier]

    def close(self) -> None:
        if self._closing:
            return
        self._closing = True
        try:
            self._atv.push_updater.stop()
        except Exception as exc:  # noqa: BLE001 - closing must finish
            _LOGGER.info("stopping push updates failed: %s", type(exc).__name__)
        try:
            self._atv.close()
        except Exception as exc:  # noqa: BLE001
            _LOGGER.info("closing an Apple TV link failed: %s", type(exc).__name__)


class PyatvAppleTvs:
    def __init__(self, scan: ScanFn | None = None, pair: PairFn | None = None, connect: ConnectFn | None = None,
                 environ: Mapping[str, str] | None = None, timeout: int = DISCOVER_TIMEOUT_S) -> None:
        self._scan = scan
        self._pair = pair
        self._connect = connect
        self._environ = os.environ if environ is None else environ  # read only (W3)
        self._timeout = timeout

    async def _scan_fn(self, **kwargs: Any) -> list[Any]:
        import pyatv

        return await (self._scan or pyatv.scan)(asyncio.get_running_loop(), timeout=self._timeout, **kwargs)

    async def discover(self) -> list[FoundAppleTv]:
        """Apple TVs (tvOS) that answer mDNS on this network, by name."""
        found = [f for f in map(_found, await self._scan_fn()) if f is not None]
        return sorted(found, key=lambda f: (f.name.lower(), f.ip))

    async def _locate(self, address: str, identifiers: Iterable[str] | None = None,
                      usable: Callable[[Any], bool] = lambda _config: True) -> list[Any]:
        """tvOS scan records for one Apple TV: by unicast to `address`, else by multicast.

        Unicast mDNS gets no answer from an Apple TV on another subnet, but a multicast scan
        reaches it through the LAN's mDNS reflector, so an empty unicast result falls back to
        multicast, filtered here by any identifier (or by address when there is none). pyatv
        must not get the identifiers for that scan: it would stop at the first matching answer,
        leaving services out of the record. A unicast answer with no `usable` record goes on to
        multicast too, and is still returned if that finds nothing.
        """
        wanted = set(identifiers or ())
        extra = {"identifier": wanted} if wanted else {}
        unicast = [c for c in await self._scan_fn(hosts=[address], **extra) if _is_tvos(c)]
        if any(map(usable, unicast)):
            return unicast
        configs = [c for c in await self._scan_fn() if _is_tvos(c)]
        if wanted:
            configs = [c for c in configs if not wanted.isdisjoint(map(str, c.all_identifiers))]
        else:
            configs = [c for c in configs if str(c.address) == address]
        if configs:
            why = "gave an incomplete answer to" if unicast else "did not answer"
            _LOGGER.info("Apple TV at %s %s a unicast scan; found it by multicast", address, why)
        elif not unicast:
            _LOGGER.warning("Apple TV at %s was not found by unicast or multicast scan", address)
        return configs or unicast

    async def scan_ip(self, ip: str) -> FoundAppleTv | None:
        """The Apple TV at one address (unicast mDNS, else multicast across subnets), or None."""
        found = [f for f in map(_found, await self._locate(ip)) if f is not None and f.ip == ip]
        return found[0] if found else None

    async def _configs(self, address: str, identifiers: Iterable[str],
                       usable: Callable[[Any], bool] = lambda _config: True) -> list[Any]:
        try:
            configs = await self._locate(address, identifiers, usable)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Apple TV scan at %s failed: %s", address, type(exc).__name__)
            raise link_error(exc) from None
        if not configs:
            raise Unreachable()
        return configs

    async def open_pairing(self, address: str, identifiers: Iterable[str], protocol: Any) -> PairingHandle:
        """A PIN pairing for `protocol` with the Apple TV at `address` (raises Unreachable if it's gone)."""
        import pyatv

        config = (await self._configs(address, identifiers))[0]
        name = self._environ.get(CLIENT_NAME_ENV) or DEFAULT_CLIENT_NAME
        return open_pairing(self._pair or pyatv.pair, lambda: config, protocol, name=name)

    async def connect(self, device: AppleTv, creds: AppleTvCreds) -> AppleTvLink:
        import pyatv

        # one Apple TV can answer from two addresses: prefer a record with AirPlay, then the stored address
        config = min(await self._configs(device.address, device.identifiers, _offers_airplay),
                     key=lambda c: (not _offers_airplay(c), str(c.address) != device.address))
        protocol = _protocols()
        lacking = [p.name for p in (protocol.AirPlay, protocol.Companion) if config.get_service(p) is None]
        if lacking:
            _LOGGER.info("Apple TV %s: scan record lacks %s; found: %s",
                         device.id, ", ".join(lacking), _services(config))
        if protocol.AirPlay.name in lacking:
            raise Unreachable()
        config.set_credentials(protocol.AirPlay, creds.airplay.reveal())
        if creds.companion is not None and device.paired.companion:
            config.set_credentials(protocol.Companion, creds.companion.reveal())
        try:
            atv = await (self._connect or pyatv.connect)(config, asyncio.get_running_loop())
        except Exception as exc:  # noqa: BLE001 - mapped; pyatv text dropped
            error = link_error(exc)
            _LOGGER.info("Apple TV %s did not connect: %s (%s)", device.id, error.kind, type(exc).__name__)
            raise error from None
        link = AppleTvLink(atv)
        if not _serves_mrp(atv):
            _LOGGER.info("Apple TV %s connected without MRP metadata; found: %s", device.id, _services(config))
            link.close()
            raise Unreachable()
        return link
