"""Entrypoint: python -m director --config director.yaml [--check-config], or python -m director setup <step>."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys
from collections.abc import Awaitable, Callable, Iterable, Mapping, MutableMapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from importlib import metadata
from pathlib import Path
from zoneinfo import ZoneInfo

import aiohttp
from aiohttp import web

from director.api import build_api_app
from director.activities.board import ActivityBoard, ListenableHa
from director.activities.model import (
    AGENDA_TODAY, BRIEFING_DAY, NWS_ALERTS, WEATHER_AIR, WEATHER_FORECAST, WEATHER_RAIN,
)
from director.activities.router import EntityRouter, RoutedHa
from director.activities.alert_rotation import AlertRotation
from director.activities.rotation import CompactRotation
from director.activities.logos import LogoStore, logo_fetch, logo_scheduler
from director.api_app_icons import install_app_icons
from director.api_sports import install_sports
from director.api_location import install_location
from director.app_icons.fetch import CappedFetch
from director.app_icons.fetch import http_fetch as icon_http_fetch
from director.app_icons.lookup import ItunesLookup
from director.app_icons.resolver import IconResolver, TaskSpawner
from director.app_icons.uploads import IconUploads
from director.card import CARD_SIZE_DEFAULT
from director.card.feed import Renderer
from director.card.render import CardRenderer
from director.card.render_pool import Record, RenderPool, inline_pool
from director.card.event.model import EventKit, EventSessions
from director.card.history import HistoryCache
from director.card.replay import CardReplay
from director.card.np_feed import NowPlayingLive
from director.card.np_render import IconSource, NowPlayingRenderer
from director.card.header.renderer import InnerRenderer, LiveRenderer
from director.card.header.templates import TEMPLATES
from director.card.header_feed import TransparentOverlay
from director.card.panel_render import PanelCardRenderer
from director.card.service import CardKit, NowPlayingKit, with_header
from director.card.snapshots import CardSnapshots
from director.card.tiles import TileCache, http_fetch
from director.api_v2 import ApiV2, install_v2
from director.clock import Clock, SystemClock
from director.render_monitor import RenderMonitor
from director.api_apple_tv import install_apple_tvs
from director.api_calendars import CalendarCheck, install_calendar_check
from director.activities.now_playing_entities import NowPlayingEntities
from director.api_ha_players import install_ha_players
from director.api_receiver import install_receiver
from director.card.hold_card import hold_card_feed
from director.splicer import Splicer
from director.card.test_card import TestCardInfo, test_card_feed
from director.config import DEFAULT_CLIENT_NAME, Config, ConfigError, SizeConfig, load_config
from director.hls_server import HlsEndpoint, StartSite, build_hls_app
from director.ha import HaClient, HaService, HaStates, NullHa
from director.ha_camera import HaCamera
from director.ha_connect import WsConnector
from director.ha_image import HaImages, HaMediaArt
from director.ha_now_playing import HaNowPlaying, NowPlayingHub
from director.interfaces import host_addresses
from director.preflight import check_runtime, prepare_dirs
from director.airplay_info import AirPlayInfo
from director.apple_tv_pyatv import PyatvAppleTvs
from director.apple_tv_setup import AppleTvSetup
from director.apple_tv_store import AppleTvStore
from director.now_playing import NowPlayingService
from director.geocode import GeocodeFetch, http_geocode_fetch
from director.location import LiveLocation, LocationSource
from director.agenda.build import NativeCalendars, build_agenda, build_tomorrow, native_calendars
from director.agenda.fetch import calendar_fetch
from director.agenda.poller import AgendaPoller, Fetch as CalendarFetch
from director.agenda.view import WithVirtualStates
from director.briefing.day import BriefingDay
from director.briefing.wanted import briefing_sports, wants_briefing
from director.nws.fetch import NwsFetch, points_url
from director.nws.fetch import nws_fetch as http_nws_fetch
from director.nws.poller import NwsAlerts
from director.nws.seed import seed_weather_alerts
from director.now_playing_ids import NOW_PLAYING_DOMAIN
from director.sports.ids import SPORTS_DOMAIN
from director.sports.fetch import (
    SCOREBOARD_MAX_BYTES, TEAMS_MAX_BYTES, DayFetch, ScoreboardFetch, TeamsFetch,
    day_scoreboard_fetch, scoreboard_fetch, sports_get, teams_fetch as espn_teams,
)
from director.sports.poller import SportsScores, wanted_sports
from director.sports.teams import TeamsDirectory
from director.sports.today import DatedFirst, TodayScores
from director.weather.check import pirate_key_checker
from director.weather.fetch import (
    OpenMeteoFetch, air_fetch, forecast_fetch, open_meteo_fetch, pirate_fetch, weather_get,
)
from director.weather.poller import RainNowcast
from director.weather.report import PolledReport, air_report, forecast_report
from director.weather.seed import seed_rain
from director.pairing_gate import PairingGate
from director.receiver_pyatv import PyatvReceivers
from director.receiver_runtime import ReceiverBoot, ReceiverRuntime, ReceiverSlot, SlotSender, resolve_receiver
from director.receiver_setup import ReceiverSetup
from director import receiver_store
from director.remuxer import Remuxer
from director.runner import Runner
from director.weather_rules import WeatherReaders, wants
from director.sender import CLIENT_NAME_ENV, Sender, SenderConfigError, check_environment, ensure_mr_register
from director.settings_store import SettingsStore
from director.snapshot import FrameGrabber, SnapshotCache
from director.setup_cli import cli as setup_cli
from director.setup_cli.deps import Deps as SetupDeps
from director.setup_cli.env_file import merge_env, read_env_file
from director.state_store import StateStore
from director.sun import AstralSun
from director.supervisor import supervise
from director.user_http import UserHttp

_LOGGER = logging.getLogger("director")
EXIT_CONFIG = 2
DEFAULT_WEB_ROOT = "/app/web"
VERSION_ENV = "HOMEVIEW_VERSION"
RENDER_WORKERS = 2  # card renders in parallel: two feeds at once, or a feed and a preview


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="director", description=__doc__,
                                     epilog="`director setup --help` lists the install steps.")
    parser.add_argument("--config", required=True, help="path to the YAML config")
    parser.add_argument("--check-config", action="store_true", help="validate the config and exit")
    parser.add_argument("--web-root", default=DEFAULT_WEB_ROOT,
                        help="built web UI directory (default %(default)s); the API works without it")
    parser.add_argument("--env-file", help="read KEY=value lines into the environment; existing variables win")
    parser.add_argument("--debug", action="store_true", help=argparse.SUPPRESS)
    return parser


def _configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
    # pyatv's DEBUG output includes pairing material; never go below WARNING.
    logging.getLogger("pyatv").setLevel(logging.WARNING)


async def _start_site(app: web.Application, host: str, port: int) -> web.AppRunner:
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, host, port).start()
    return runner


def resolve_version() -> str:
    """The image's release version or git sha (HOMEVIEW_VERSION), else the installed package version."""
    env = os.environ.get(VERSION_ENV, "").strip()
    if env:
        return env
    try:
        return metadata.version("homestage")
    except metadata.PackageNotFoundError:
        return "dev"


class LazyHttp:
    """One aiohttp session for card pictures and tiles, opened on first use; close() at shutdown."""

    def __init__(self) -> None:
        self._session: aiohttp.ClientSession | None = None

    def get(self, url: str, **kwargs):
        if self._session is None:
            self._session = aiohttp.ClientSession()
        return self._session.get(url, **kwargs)

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()


@dataclass(frozen=True)
class Services:
    runner: Runner
    hls_app: web.Application
    api_app: web.Application
    ha: HaStates
    ws_connector: WsConnector | None = None
    card_kit: CardKit | None = None
    http: LazyHttp | None = None
    slot: ReceiverSlot | None = None
    setup: ReceiverSetup | None = None
    hls: HlsEndpoint | None = None
    now_playing: NowPlayingService | None = None
    apple_tv_setup: AppleTvSetup | None = None
    gate: PairingGate | None = None
    icons: IconResolver | None = None
    icon_tasks: TaskSpawner | None = None
    ha_now_playing: HaNowPlaying | None = None
    alerts: NwsAlerts | None = None
    rain: RainNowcast | None = None
    sports: SportsScores | None = None
    agenda: AgendaPoller | None = None
    seed: Callable[[], Awaitable[None]] | None = None  # offers the default Weather alerts activity, once
    native: NativeCalendars | None = None  # close after the agenda pollers have stopped
    calendar_check: CalendarCheck | None = None  # its check in flight uses native.http
    forecast: PolledReport | None = None  # the briefing card's, like the three below
    air: PolledReport | None = None
    tomorrow: AgendaPoller | None = None
    briefing_day: BriefingDay | None = None
    today_games: TodayScores | None = None

    async def close(self) -> None:
        """End both setup sessions, drop the Apple TV links, stop serving HLS and close the network
        clients the services opened."""
        if self.setup is not None:
            await self.setup.close()
        if self.apple_tv_setup is not None:
            await self.apple_tv_setup.close()
        if self.now_playing is not None:
            await self.now_playing.close()
        if self.ha_now_playing is not None:
            await self.ha_now_playing.close()
        if self.icon_tasks is not None:
            await self.icon_tasks.close()
        if self.gate is not None:
            await self.gate.close()
        if self.hls is not None:
            await self.hls.close()
        if self.ws_connector is not None:
            await self.ws_connector.close()
        if self.http is not None:
            await self.http.close()
        if self.calendar_check is not None:
            await self.calendar_check.close()
        if self.native is not None:
            await self.native.close()


def ha_token(cfg: Config, environ: Mapping[str, str]) -> str | None:
    """The HA token from the env var `ha.token_env` names; None when HA is unconfigured or it is unset."""
    if cfg.ha is None:
        return None
    return environ.get(cfg.ha.token_env, "").strip() or None


def card_size(cfg: Config) -> SizeConfig:
    """Cards render at the configured square output size, else 1088 × 1088."""
    size = cfg.output_size
    return size if size is not None and size.w == size.h else CARD_SIZE_DEFAULT

# The Now Playing scene already says what is playing: its header draws every other activity, never this one.
NO_NOW_PLAYING_ISLAND = frozenset(TEMPLATES) - {"now_playing"}
# Likewise the agenda card already says what is next: its header never draws the calendar activity.
NO_CALENDAR_ISLAND = frozenset(TEMPLATES) - {"calendar"}
# An event card is a celebration: its header carries a weather alert and nothing else.
ALERTS_ONLY = frozenset({"alert"})


@dataclass(frozen=True)
class HaPictures:
    """What fetches pictures from HA's REST API: image entities, and media players' artwork."""

    images: HaImages | None = None
    media_art: HaMediaArt | None = None
    camera: HaCamera | None = None


def build_ha_pictures(cfg: Config, clock: Clock, environ: Mapping[str, str], http: LazyHttp) -> HaPictures:
    """The HA token reaches HaImages and HaMediaArt here and nowhere else."""
    token = ha_token(cfg, environ)
    if cfg.ha is None or not token:
        return HaPictures()
    return HaPictures(HaImages(http, cfg.ha.url, token, clock), HaMediaArt(http, cfg.ha.url, token, clock),
                      HaCamera(http, cfg.ha.url, token))


class _NoMediaArt:
    async def get(self, entity_id: str, picture: str) -> None:
        return None


def build_card_kit(cfg: Config, ha: HaStates, clock: Clock, settings: SettingsStore,
                   environ: Mapping[str, str], http: LazyHttp, version: str,
                   slot: ReceiverSlot | None = None, now_playing: NowPlayingLive | None = None,
                   icons: IconSource | None = None, images: HaImages | None = None,
                   camera: HaCamera | None = None, virtual: Mapping[str, ListenableHa] | None = None,
                   location: LocationSource | None = None, pool: RenderPool | None = None,
                   record: Record | None = None) -> CardKit:
    """The card renderer and its sources; `images` and `camera` come from build_ha_pictures. `virtual` maps a
    reserved entity domain (`nws`) to the in-process source that serves it, for the activity board only. `location`
    is the home as it is now (default: the config's): every renderer, feed and preview takes its zone from it when
    it is built, and the shared previews rebuild when it moves. `pool` runs every render (default: inline), except
    an event card's frames, which get a thread per feed, timed into `record`."""
    pool = inline_pool() if pool is None else pool
    where = location or (lambda: cfg.location)
    tiles = TileCache(data_dir(cfg) / "tiles", http_fetch(http, version), clock)
    size = card_size(cfg).w
    zone = lambda: where().zone  # noqa: E731
    # One board for every feed: edits reach them all.
    board = ActivityBoard(lambda: settings.current().activities, EntityRouter(ha, virtual or {}))
    logos = LogoStore(logo_fetch(http, version), cfg.logo_hosts, clock, logo_scheduler(), on_ready=board.edited)
    # One compact rotation per board, so every feed shows the same activity beside the island.
    rotation = CompactRotation(clock.monotonic, lambda: settings.current().compact_rotate_s)
    # Agenda feeds have fewer candidates, so they rotate on their own: their looks must not move the others' compact.
    agenda_rotation = CompactRotation(clock.monotonic, lambda: settings.current().compact_rotate_s)
    # Event feeds too: with only alerts to choose from, a shared one would reset the others' compact.
    event_rotation = CompactRotation(clock.monotonic, lambda: settings.current().compact_rotate_s)
    # And one alert rotation, on the same interval, so every feed shows the same alert.
    alerts = AlertRotation(clock.monotonic, lambda: settings.current().compact_rotate_s)

    def new_renderer() -> Renderer:
        tz = zone()
        return with_header(CardRenderer(size, tz), tz, board, clock, logos, rotation, alerts=alerts)

    def new_agenda_renderer() -> Renderer:
        tz = zone()
        return with_header(CardRenderer(size, tz), tz, board, clock, logos, agenda_rotation,
                           NO_CALENDAR_ISLAND, alerts)

    def plain_for(tz: ZoneInfo) -> Renderer:
        return with_header(CardRenderer(size, tz), tz)

    def plain_renderer() -> Renderer:
        """The clock and never an activity: the setup test card, the hold card, previews and replays. A preview
        or a replay is not "now", so it must not show the live activity or touch the board's reason log."""
        return plain_for(zone())

    def event_header(inner: InnerRenderer) -> Renderer:
        tz = zone()
        return with_header(inner, tz, board, clock, logos, event_rotation, ALERTS_ONLY, alerts).with_clock(False)

    def frame_pool() -> RenderPool:
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="event")
        return RenderPool(executor) if record is None else RenderPool(executor, record=record)

    def entity_state(entity_id: str) -> str | None:
        data = ha.entity(entity_id)
        return None if data is None else data.state

    events = EventKit(live=now_playing, headed=event_header, sessions=EventSessions(), frame_pool=frame_pool,
                      size=size, state=entity_state, zone=zone)

    renderer = LiveRenderer(plain_for, where)  # previews and one-off frames; each feed gets its own

    def test_card_info() -> TestCardInfo | None:
        runtime = None if slot is None else slot.current
        return None if runtime is None else TestCardInfo(runtime.device.client_name, runtime.bind_ip)

    np_kit = None if now_playing is None else NowPlayingKit(
        live=now_playing,
        renderer=lambda: with_header(NowPlayingRenderer(size, zone()), zone(), board, clock, logos, rotation,
                                     NO_NOW_PLAYING_ISLAND, alerts),
        preview=LiveRenderer(lambda tz: with_header(NowPlayingRenderer(size, tz), tz), where),
        icons=icons)
    return CardKit(renderer=renderer, ha=RoutedHa(ha, virtual or {}), images=images, camera=camera, tiles=tiles,
                   panel_renderer=LiveRenderer(lambda tz: with_header(PanelCardRenderer(tz), tz), where),
                   new_renderer=new_renderer,
                   new_agenda_renderer=new_agenda_renderer,
                   new_panel_renderer=lambda: with_header(PanelCardRenderer(zone()), zone(), board, clock, logos,
                                                          rotation, alerts=alerts),
                   new_header_renderer=lambda: with_header(TransparentOverlay(), zone(), board, clock, logos, rotation,
                                                           alerts=alerts),
                   clock=clock, settings=settings.current,
                   key_env=None if cfg.map_tiles is None else cfg.map_tiles.key_env, environ=environ,
                   test_card=lambda: test_card_feed(plain_renderer(), clock, zone, test_card_info, pool),
                   hold_card=lambda label: hold_card_feed(plain_renderer(), clock, zone, label, pool),
                   now_playing=np_kit, event=events, board=board, pool=pool)


def data_dir(cfg: Config) -> Path:
    """Where the director keeps its files (plan M2): the state file's directory."""
    return Path(cfg.state_path).parent


def reported_apps(apple_tvs: AppleTvStore,
                  ha_players: Callable[[], Mapping[str, str]] | None = None) -> dict[str, str | None]:
    """Every app an Apple TV has reported playing, by bundle id (the first name seen wins), and each
    configured HA player's `ha.<object_id>` key by the player's name (an icon can be uploaded for it)."""
    apps: dict[str, str | None] = {}
    for device in apple_tvs.library.devices:
        for app in device.recent_apps:
            apps.setdefault(app.bundle_id, app.name)
    for key, name in (ha_players() if ha_players is not None else {}).items():
        apps.setdefault(key, name)
    return apps


def build_icons(cfg: Config, settings: SettingsStore, apple_tvs: AppleTvStore, clock: Clock,
                fetch: CappedFetch) -> tuple[IconResolver, TaskSpawner]:
    """App icons under <data>/app-icons: uploads, then the iTunes cache for the settings' storefront."""
    root = data_dir(cfg) / "app-icons"
    tasks = TaskSpawner()
    lookup = ItunesLookup(fetch, clock, root / "itunes", lambda: settings.current().icon_storefront)

    resolver = IconResolver(IconUploads(root / "uploads"), lookup, tasks.spawn, clock,
                            known_apps=lambda: list(reported_apps(apple_tvs)))
    return resolver, tasks


def build_setup(cfg: Config, boot: ReceiverBoot, runner: Runner, slot: ReceiverSlot, remuxer: Remuxer,
                clock: Clock, http: LazyHttp, gate: PairingGate | None = None) -> ReceiverSetup:
    """The wizard's controller; read-only when the config file manages the receiver."""
    return ReceiverSetup(
        runner=runner, slot=slot, receivers=PyatvReceivers(info=AirPlayInfo(http).fetch),
        save=lambda record, creds: receiver_store.save(data_dir(cfg), record, creds),
        clock=clock, remuxer=remuxer, addresses=host_addresses, managed=boot.managed,
        fixed_bind_ip=cfg.hls.bind_ip, gate=gate)


def build_ha(cfg: Config, clock: Clock, on_change, environ: Mapping[str, str],
             on_entity_change=lambda _entity_id, _before, _after: None) -> tuple[HaService, WsConnector | None]:
    """HaClient when `ha` is configured and its token env var is set; NullHa ('unconfigured') otherwise."""
    if cfg.ha is None:
        return NullHa(), None
    token = ha_token(cfg, environ)
    if not token:
        _LOGGER.error("ha is configured but %s is not set; Home Assistant rules will not match",
                      cfg.ha.token_env)
        return NullHa(), None
    connector = WsConnector()
    return HaClient(cfg.ha.ws_url, token, connector, clock, on_change, on_entity_change=on_entity_change), connector


def build_services(
    cfg: Config, boot: ReceiverBoot, clock: Clock, web_root: Path | None, version: str,
    environ: Mapping[str, str] | None = None, start_site: StartSite | None = None,
    icon_fetch: CappedFetch | None = None, nws_fetch: NwsFetch | None = None,
    agenda_fetch: CalendarFetch | None = None,
    geocode_fetch: GeocodeFetch | None = None, rain_fetch: OpenMeteoFetch | None = None,
    sports_fetch: ScoreboardFetch | None = None, teams_fetch: TeamsFetch | None = None,
    pool: RenderPool | None = None, user_http: UserHttp | None = None, record: Record | None = None,
    forecast_reply: OpenMeteoFetch | None = None, air_reply: OpenMeteoFetch | None = None,
    sports_day_fetch: DayFetch | None = None,
) -> Services:
    """Wire everything with its dependencies. Needs a running loop (the Remuxer creates futures).

    The receiver slot starts empty: `await services.slot.apply(boot.runtime)` binds HLS and
    makes the boot receiver playable (serve does this before the runner starts)."""
    check_environment()  # fail fast, even before a receiver is set up
    settings = SettingsStore(cfg.resolved_settings_path, cfg)
    location = LiveLocation(cfg.location, settings.current)  # the home now: the web override over the config
    runner: Runner | None = None
    env = os.environ if environ is None else environ
    ha, connector = build_ha(cfg, clock, lambda: runner and runner.ha_changed(), env,
                             lambda *change: runner and runner.ha_entity_changed(*change))
    ha.set_entities(settings.current().ha_entities())
    http = LazyHttp()
    hls_app = build_hls_app(cfg.hls.out_dir)
    hls = HlsEndpoint(hls_app, cfg.hls.port, start_site or _start_site)
    slot = ReceiverSlot(lambda rt: Sender(rt.device, rt.credentials), cfg.hls.url_for, hls)
    apple_tvs = AppleTvStore(data_dir(cfg))
    boundary = PyatvAppleTvs()
    icons, icon_tasks = build_icons(cfg, settings, apple_tvs, clock, icon_fetch or icon_http_fetch(http, version))
    now_playing = NowPlayingService(apple_tvs, boundary, clock, lambda: runner and runner.now_playing_changed(),
                                    on_app=lambda bundle_id: icons.prefetch([bundle_id]))
    pictures = build_ha_pictures(cfg, clock, env, http)
    ha_now_playing = HaNowPlaying(ha, pictures.media_art or _NoMediaArt(), clock,
                                  lambda: runner and runner.now_playing_changed(),
                                  lambda: settings.current().ha_players(),
                                  on_app=lambda bundle_id: icons.prefetch([bundle_id]))
    hub = NowPlayingHub(now_playing, ha_now_playing)
    weather = nws_fetch or http_nws_fetch(http, version)
    alerts = NwsAlerts(weather, clock, location, lambda: wants(settings.current(), NWS_ALERTS))
    weather_http = weather_get(http, version)
    pirate = pirate_fetch(weather_http)
    rain = RainNowcast(rain_fetch or open_meteo_fetch(weather_http), pirate, clock, location,
                       lambda: settings.current().weather,
                       lambda: wants(settings.current(), WEATHER_RAIN))
    sports = SportsScores(sports_fetch or scoreboard_fetch(sports_get(http, version, SCOREBOARD_MAX_BYTES)), clock,
                          lambda: wanted_sports(settings.current()))
    native = native_calendars(clock, user_http)
    agenda = build_agenda(settings.current, agenda_fetch or calendar_fetch(ha), ha.entity, clock,
                          lambda: location().zone, native.factories())
    forecast = forecast_report(forecast_reply or forecast_fetch(weather_http), clock, location,
                               lambda: wants_briefing(settings.current()), AstralSun(location))
    air = air_report(air_reply or air_fetch(weather_http), clock, location,
                     lambda: wants_briefing(settings.current()))
    tomorrow = build_tomorrow(settings.current, agenda_fetch or calendar_fetch(ha), ha.entity, clock,
                              lambda: location().zone, native.tomorrow_factories())
    today_games = TodayScores(
        sports_day_fetch or day_scoreboard_fetch(sports_get(http, version, SCOREBOARD_MAX_BYTES)), clock,
        lambda: location().zone, lambda: briefing_sports(settings.current()))
    briefing_day = BriefingDay(agenda, tomorrow, DatedFirst(today_games, sports), settings.current, clock,
                               lambda: location().zone)
    kit = build_card_kit(cfg, ha, clock, settings, env, http, version, slot, hub, icons.icon_for, pictures.images,
                         pictures.camera,
                         virtual={"nws": alerts, WEATHER_RAIN: rain, SPORTS_DOMAIN: sports, AGENDA_TODAY: agenda,
                                  WEATHER_FORECAST: forecast, WEATHER_AIR: air, BRIEFING_DAY: briefing_day,
                                  NOW_PLAYING_DOMAIN: NowPlayingEntities(hub, icons.icon_for)},
                         location=location, pool=pool, record=record)
    remux_kwargs = dict(clock=clock, output_size=cfg.output_size, threads=cfg.ffmpeg_threads,
                        card_feeds=kit.feed, card_size=card_size(cfg), overlay_feeds=kit.overlay_feed,
                        camera_streams=None if pictures.camera is None else pictures.camera.stream)
    # The shared remuxer serves the setup wizard; shows run on per-source remuxers behind the splicer.
    remuxer = Remuxer(cfg.hls.out_dir, slot.base_url, **remux_kwargs)
    runner = Runner(
        tz=lambda: location().zone,
        sender=SlotSender(slot),
        source_remuxers=lambda src_dir: Remuxer(str(src_dir), slot.base_url, hold_feeds=kit.hold_feed, **remux_kwargs),
        splicer=Splicer(Path(cfg.hls.out_dir), clock, base_url=slot.base_url),
        store=StateStore(cfg.state_path),
        clock=clock,
        settings=settings.current,
        sun=AstralSun(location),
        ha=WithVirtualStates(ha, {AGENDA_TODAY: agenda}),  # a rule on agenda.today reads it like any entity
        configured=boot.runtime is not None,
        now_playing=hub,
        weather=WeatherReaders(lambda: alerts.entity(NWS_ALERTS), lambda: rain.entity(WEATHER_RAIN),
                               lambda: alerts.covered),
        sports=sports.entity,
    )
    gate = PairingGate(clock)  # one pairing at a time: the receiver wizard or Add Apple TV
    setup = build_setup(cfg, boot, runner, slot, remuxer, clock, http, gate)
    apple_tv_setup = AppleTvSetup(gate, boundary, apple_tvs, now_playing)
    snapshots = SnapshotCache(FrameGrabber(asyncio.create_subprocess_exec, clock), clock)
    api_app = build_api_app(runner, cfg.resolved_allowed_hosts)
    install_receiver(api_app, setup)
    install_apple_tvs(api_app, apple_tv_setup, now_playing, apple_tvs, settings.current)
    install_app_icons(api_app, icons, lambda: reported_apps(apple_tvs, ha_now_playing.players))
    install_ha_players(api_app, ha_now_playing)
    install_location(api_app, ha, geocode_fetch or http_geocode_fetch(http, version))
    install_sports(api_app, TeamsDirectory(teams_fetch or espn_teams(sports_get(http, version, TEAMS_MAX_BYTES)), clock))

    alerts.add_listener(lambda: runner.weather_changed())  # a new alert or rain forecast starts a rule at once
    rain.add_listener(lambda: runner.weather_changed())
    agenda.add_listener(lambda: runner.agenda_changed())  # an event ending starts or ends the agenda rule at once
    ha.add_listener(agenda.ha_changed)  # a listed calendar changing refetches
    sports.add_listener(runner.sports_changed)  # a wanted team going live (or not) starts or ends a rule at once
    location.add_listener(alerts.location_changed)
    location.add_listener(rain.location_changed)
    location.add_listener(forecast.location_changed)
    location.add_listener(air.location_changed)
    ha.add_listener(tomorrow.ha_changed)
    location.add_listener(today_games.wake)  # a new zone can be a new day

    def after_save() -> None:
        location.refresh()  # first: the alerts and the zone are already the new place's when the rest looks
        icons.settings_saved()
        ha_now_playing.reconcile()  # after set_entities: new players are tracked, removed ones dropped
        alerts.wake()  # an activity may now want the alerts, or no longer
        rain.settings_changed()  # likewise the rain, whose provider or key may have changed too
        sports.wake()  # and the built-in scores: a team may now be wanted, or not
        agenda.wake()  # and the calendars: listed, unlisted or wanted by a new rule
        forecast.wake()  # and the briefing card's reads: it may have been added or removed
        air.wake()
        tomorrow.wake()
        today_games.wake()
        if kit.board is not None:
            kit.board.edited()  # running feeds look at the activities again

    calendar_check = install_calendar_check(api_app, native.http, lambda: settings.current().calendar_sources)
    replay = CardReplay(kit, HistoryCache(ha, clock), clock, lambda: location().zone)
    install_v2(api_app, runner, ApiV2(cfg, settings, snapshots, web_root, version, ha, card_kit=kit, location=location,
                                      card_snapshots=CardSnapshots(kit, clock), card_replay=replay,
                                      receiver=setup.committed, apple_tvs=lambda: apple_tvs.library.ids,
                                      after_save=after_save, weather_check=pirate_key_checker(pirate)))
    async def seed() -> None:
        await seed_weather_alerts(settings, weather, points_url(location().lat, location().lon), after_save)
        seed_rain(settings, after_save)  # after the alerts: a Weather alerts activity added later still goes first

    return Services(runner, hls_app, api_app, ha, connector, kit, http, slot, setup, hls, now_playing, apple_tv_setup,
                    gate, icons, icon_tasks, ha_now_playing, alerts, rain, sports, agenda, seed, native, calendar_check,
                    forecast, air, tomorrow, briefing_day, today_games)


async def serve(cfg: Config, boot: ReceiverBoot, web_root: Path | None = None,
                version: str | None = None) -> None:
    clock = SystemClock()
    # Card rendering runs here, off the loop; image decodes keep the default executor.
    executor = ThreadPoolExecutor(max_workers=RENDER_WORKERS, thread_name_prefix="render")
    monitor = RenderMonitor(clock)
    try:
        await _serve(cfg, boot, web_root, version, clock, RenderPool(executor, record=monitor.record), monitor)
    finally:  # after every feed has stopped and drained its lane
        await asyncio.get_running_loop().run_in_executor(
            None, partial(executor.shutdown, wait=True, cancel_futures=True))
    _LOGGER.info("stopped")


async def _serve(cfg: Config, boot: ReceiverBoot, web_root: Path | None, version: str | None, clock: Clock,
                 pool: RenderPool, monitor: RenderMonitor) -> None:
    services = build_services(cfg, boot, clock, web_root, version or resolve_version(), pool=pool,
                              record=monitor.record)
    runner = services.runner
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, lambda: asyncio.ensure_future(runner.shutdown()))
    await services.slot.apply(boot.runtime)
    set_boot_client_name(boot.runtime, os.environ)
    api_site = await _start_site(services.api_app, cfg.api.bind_ip, cfg.api.port)
    _log_receiver(boot)
    _LOGGER.info("serving the API on %s:%d", cfg.api.bind_ip, cfg.api.port)
    background = {
        "home-assistant": services.ha.run,
        "now-playing": services.now_playing.run,
        "ha-now-playing": services.ha_now_playing.run,
        "weather-alerts": services.alerts.run,
        "rain": services.rain.run,
        "sports": services.sports.run,
        "sports-today": services.today_games.run,
        "agenda": services.agenda.run,
        "agenda-tomorrow": services.tomorrow.run,
        "forecast": services.forecast.run,
        "air-quality": services.air.run,
        "seed": services.seed,  # returns once the default activities have been offered
        "render-monitor": monitor.run,
    }
    tasks = tuple(asyncio.create_task(supervise(name, run, clock)) for name, run in background.items())
    services.icons.start()  # prefetch the icons of the apps the Apple TVs have reported
    try:
        await runner.run()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await services.close()
        await api_site.cleanup()


def set_boot_client_name(runtime: ReceiverRuntime | None, environ: MutableMapping[str, str]) -> None:
    """Plan W3: the pairing name the patched pyatv reads, set once at boot from the receiver.

    After boot only receiver code writes it (the sender's connect, the wizard's pairing); Apple TV
    pairing and links read whatever the receiver set, so a background reconnect never races the wizard."""
    environ[CLIENT_NAME_ENV] = DEFAULT_CLIENT_NAME if runtime is None else runtime.device.client_name


def _log_receiver(boot: ReceiverBoot) -> None:
    runtime = boot.runtime
    if runtime is None:
        _LOGGER.info("no receiver set up yet: open the web UI to set up your HomeView")
        return
    source = "the config file" if boot.managed else "the setup wizard"
    _LOGGER.info("receiver %s (from %s); serving HLS on %s", runtime.device.ip, source, runtime.bind_ip)


def _load_env_file(path: str) -> None:
    """Named on the command line, so it must exist."""
    if not Path(path).exists():
        raise ConfigError(f"env file {path} does not exist")
    os.environ.update(merge_env(read_env_file(path), os.environ))


def main(argv: list[str] | None = None,
         host_ips: Callable[[], Iterable[str]] = lambda: [a.ip for a in host_addresses()],
         setup_deps: SetupDeps | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["setup"]:  # its own parser: most steps run before there is a config
        return setup_cli.main(argv[1:], setup_deps)
    parser = _parser()
    args = parser.parse_args(argv)
    if args.debug:
        parser.error("--debug is not supported: pyatv debug logs include pairing material")
    _configure_logging()
    ensure_mr_register()
    try:
        if args.env_file is not None:
            _load_env_file(args.env_file)
        cfg = load_config(args.config)
        problems = check_runtime(cfg, host_ips())
        if problems:
            print("\n".join(f"director: {problem}" for problem in problems), file=sys.stderr)
            return EXIT_CONFIG
        if args.check_config:
            print(f"ok: {args.config}")
            return 0
        prepare_dirs(cfg)
        boot = resolve_receiver(cfg, os.environ, data_dir(cfg))
        asyncio.run(serve(cfg, boot, Path(args.web_root)))
    except (ConfigError, SenderConfigError) as exc:
        print(f"director: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    return 0


if __name__ == "__main__":
    sys.exit(main())
