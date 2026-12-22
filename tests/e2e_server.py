"""Browser e2e backend: the real API app and settings store with a fake director and frame grabber.

    uv run --frozen python -m tests.e2e_server --web-root web/dist --data-dir <dir> --port 8793

Serves the built UI at the same origin as the API, like production. Settings persist to
<data-dir>/settings.json (reset on start) so a spec can reload and read the file back.

`--receiver` picks how the receiver is set up at boot: `configured` (saved by the wizard, the
default), `unconfigured` (the wizard opens) or `managed` (the config file owns it). The wizard
talks to a fake pyatv: it finds two HomeViews and an Apple TV, and pairs with PIN 1234.

Add Apple TV talks to a second fake pyatv on the same pairing gate: it finds Living Room Apple TV
(PIN 1234 for both codes), which plays Severance in the TV app with artwork once it's paired and
connected (the first connect fails, then the retry 1 s later succeeds). The Apple TV library starts
empty on every boot, unless `--seed-apple-tv` saves Living Room Apple TV as paired, playing in
Example+ and having reported Example+ and Example Radio (the App icons spec's backend).

`--seed-ha-player` adds an HA media player to the canned Home Assistant: Kitchen Speaker, playing
Tidewater in its own app (no bundle id), with an artwork proxy picture. Its artwork comes from a
stand-in, not HTTP (HaMediaArt's own tests cover the fetch). The stub HA sends no live updates, so
the player's state is read when settings are saved (the provider's reconcile).

App icons are looked up in a fake App Store: Example+ has a synthetic icon there, every other app
is a miss. Uploads and the lookup cache start empty on every boot.

Native calendars (ICS links and CalDAV accounts) are mocked: see `mock_native_calendars`.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import io
import json
import shutil
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any
from urllib.parse import parse_qs, urlsplit

from aiohttp import web
from PIL import Image, ImageDraw

from director import machine as m
from director.__main__ import build_icons, reported_apps
from director.api_ha_players import install_ha_players
from director.ha_now_playing import HaNowPlaying, NowPlayingHub
from director.api import build_api_app
from director.api_app_icons import install_app_icons
from director.app_icons.fetch import FetchFailed
from director.api_apple_tv import install_apple_tvs
from director.api_receiver import install_receiver
from director.apple_tv_pyatv import PyatvAppleTvs
from director.apple_tv_setup import AppleTvSetup
from director.apple_tv_store import CREDS_DIR, LIBRARY_FILE, AppleTv, AppleTvCreds, AppleTvStore, Paired
from director.card.header_feed import TransparentOverlay
from director.card.np_render import NowPlayingRenderer
from director.card.test_card import TestCardInfo, test_card_feed
from director.api_sports import install_sports
from director.api_v2 import ApiV2, install_v2
from director.sports.teams import TeamsDirectory
from tests.sports_fixtures import raw as sports_fixture
from director.clock import Clock, SystemClock
from director.config import AirPlayServiceConfig, Config, Credentials
from director.interfaces import Address
from director.receiver_pyatv import PyatvReceivers
from director.receiver_runtime import ReceiverBoot, ReceiverSlot, resolve_receiver
from director.receiver_setup import ReceiverSetup
from director.receiver_store import ReceiverRecord, save
from director.evaluator import next_local_midnight
from director.card.history import HistoryCache
from director.card.render import CardRenderer
from director.card.replay import CardReplay
from director.card.service import CardKit, NowPlayingKit, with_header
from director.card.snapshots import CardSnapshots
from director.ha import CONNECTED, Entity, EntityData, HistoryRecord
from director.now_playing import NowPlayingService
from director.pairing_gate import PairingGate
from director.runner import Runner
from director.settings_store import SettingsStore
from director.snapshot import Snapshot, SnapshotCache
from director.state_store import StateStore
from director.sun import AstralSun
from tests.fakes import FakeAtvConfig, FakePlaying, FakePyatv, FakeRemuxer, FakeScanConfig, FakeSender

# Noon in New York on a winter Sunday: every sun-based rule still starts later today, so each
# dashboard control the specs use is present. The specs pin the browser to the same instant.
FIXED_NOW = "2026-12-06T12:00:00-05:00"


class FixedClock:
    """Wall time frozen at one instant; monotonic time and sleeping stay real."""

    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now

    def monotonic(self) -> float:
        return SystemClock().monotonic()

    async def sleep(self, seconds: float) -> None:
        await SystemClock().sleep(seconds)


DEFAULT_FRAME = Path(__file__).parent / "fixtures" / "frame_320x180.jpg"
FRAME_SIZE = (3840, 2160)  # what the fake source claims; the fixture JPEG is a small stand-in
HOSTS = ("localhost", "127.0.0.1")


RECEIVER_MODES = ("configured", "unconfigured", "managed")
PAIRING_PIN = "1234"
LIVING_ROOM = FakeScanConfig("Living Room", "192.168.1.50", "HomeAccessory17,1", identifier="AA:BB:CC:DD:EE:FF",
                             properties={"features": "0x4A7FDE55,0x3C177BDE", "acl": "0"})
FAKE_DEVICES = (
    LIVING_ROOM,
    FakeScanConfig("Kitchen", "192.168.1.51", "HomeAccessory17,1", identifier="AA:BB:CC:DD:EE:02"),
    FakeScanConfig("Den", "192.168.1.40", "AppleTV14,1", identifier="AA:BB:CC:DD:EE:03"),
)
HOST_ADDRESSES = (Address("192.168.1.10", 24, "eth0"), Address("192.0.2.15", 24, "eth1"))
LIVING_ROOM_ATV = FakeAtvConfig("Living Room Apple TV", "192.168.1.31", identifier="ATV-LIVING", model="Apple TV 4K")
ATV_APPS = [("com.apple.TVWatchList", "TV"), ("com.netflix.Netflix", "Netflix"), ("com.google.ios.youtube", "YouTube"),
            ("com.plexapp.plex", "Plex"), ("com.disney.disneyplus", "Disney+")]
SEVERANCE = FakePlaying("Playing", title="Woe’s Hollow", series="Severance", season=2, episode=7,
                        position=1260, total_time=3300, hash="severance-s2e7")


def artwork_png(size: int = 600) -> bytes:
    """A stand-in poster: a dark blue field with a pale band, so the card's art and its tint show."""
    image = Image.new("RGB", (size, size), (28, 52, 92))
    ImageDraw.Draw(image).rectangle((0, size * 2 // 5, size, size * 3 // 5), fill=(214, 226, 240))
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


SEEDED_ID = "living-room-apple-tv"
SEEDED_APPS = (("com.example.player", "Example+"), ("com.example.radio", "Example Radio"))
LOOKUP_URL = "https://itunes.apple.com/lookup"
STORE_ICONS = {"com.example.player": "https://is1-ssl.mzstatic.com/image/thumb/e2e/example-player/512x512bb.png"}


def store_icon_png() -> bytes:
    """Example+'s App Store icon: an indigo field with a white ring (synthetic)."""
    image = Image.new("RGB", (512, 512), (59, 63, 158))
    ImageDraw.Draw(image).ellipse((136, 136, 376, 376), outline=(255, 255, 255), width=44)
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def fake_app_store():
    """A CappedFetch for the icon lookup: Example+ is found, every other app is a miss."""
    icon = store_icon_png()

    async def fetch(url: str, max_bytes: int) -> bytes:
        if url.startswith(LOOKUP_URL + "?"):
            bundle = parse_qs(urlsplit(url).query).get("bundleId", [""])[0]
            art = STORE_ICONS.get(bundle)
            results = [{"bundleId": bundle, "artworkUrl512": art}] if art else []
            return json.dumps({"resultCount": len(results), "results": results}).encode()
        if url in STORE_ICONS.values():
            return icon
        raise FetchFailed("e2e: no such URL")

    return fetch


def seed_apple_tv(store: AppleTvStore) -> None:
    """Living Room Apple TV, paired for now playing, having reported the seeded apps."""
    store.save_device(AppleTv(id=SEEDED_ID, name=LIVING_ROOM_ATV.name, identifiers=(LIVING_ROOM_ATV.identifier,),
                              address=str(LIVING_ROOM_ATV.address), paired=Paired(airplay=True, companion=False)),
                      AppleTvCreds(Credentials("E2E-FAKE-ATV-CREDS")))
    for bundle_id, name in reversed(SEEDED_APPS):
        store.note_app(SEEDED_ID, bundle_id, name)


def fake_apple_tvs() -> FakePyatv:
    """One Apple TV that plays Severance in the TV app, with artwork and five installed apps. Its
    first connect fails, as a real one is still connecting when Add Apple TV's Done loads; the
    service retries after its 1 s backoff."""
    fake = FakePyatv([LIVING_ROOM_ATV], pin=PAIRING_PIN, credentials="E2E-FAKE-ATV-CREDS")
    fake.connect_script = [ConnectionRefusedError("e2e: not connected yet")]
    fake.playing = SEVERANCE
    fake.app = ATV_APPS[0]
    fake.app_list = list(ATV_APPS)
    fake.artwork_bytes = artwork_png()
    return fake
SAVED_RECEIVER = ReceiverRecord(
    name="Living Room", ip="192.168.1.50",
    airplay_service=AirPlayServiceConfig(identifier="AA:BB:CC:DD:EE:FF", port=7000, name="Living Room",
                                         properties={"model": "HomeAccessory17,1"}),
    client_name="HomeStage", bind_ip="192.168.1.10")


def make_config(data_dir: Path, port: int, receiver: str = "configured") -> Config:
    device = {"device": {"ip": "192.168.1.50", "identifier": "AA:BB:CC:DD:EE:FF"}} if receiver == "managed" else {}
    bind = {"bind_ip": "192.168.1.10"} if receiver == "managed" else {}
    return Config.model_validate({
        **device,
        "hls": {**bind, "port": port + 1, "out_dir": str(data_dir / "hls")},
        "api": {"bind_ip": "127.0.0.1", "port": port},
        "source_url": "https://cam.example/stream/index.m3u8",
        "location": {"lat": 41.004081, "lon": -122.4014, "tz": "America/New_York"},
        "state_path": str(data_dir / "state.json"),
        "crop": {"x": 1680, "y": 0, "w": 2160, "h": 2160},
        "output_size": {"w": 1088, "h": 1088},
        "allowed_hosts": [f"{host}:{port}" for host in HOSTS],
        "ha": {"url": "http://homeassistant.local:8123"},
    })


class FakeGrabber:
    def __init__(self, jpeg: bytes) -> None:
        self._jpeg = jpeg

    async def grab(self, url: str) -> Snapshot:
        return Snapshot(self._jpeg, FRAME_SIZE)  # type: ignore[arg-type]


FOOD_ORDER_STATES = ("in_the_works", "confirmed", "picking_up_order", "out_for_delivery", "arriving_soon",
                     "dropoff_arrived", "delivered")

# A canned Home Assistant: the entity picker searches these, and rules read their states.
ENTITIES = (
    Entity("binary_sensor.nursery_room_noise", "Nursery room noise", "off"),
    Entity("sensor.nursery_room_sound_level", "Nursery room sound level", "41 dB"),
    Entity("sensor.nursery_room_temperature", "Nursery room temperature", "68.4 °F"),
    Entity("light.nursery_lamp", "Nursery lamp", "off"),
    Entity("sensor.delivery_status", "Delivery status", "On the way"),
    Entity("sensor.delivery_pin", "Delivery PIN", "4821"),
    Entity("image.delivery_courier_photo", "Delivery courier photo", "2026-12-06T19:20:00+00:00"),
    Entity("camera.workshop_printer", "Workshop printer camera", "idle"),
    Entity("camera.front_door", "Front door camera", "idle"),
    Entity("binary_sensor.front_door_ring", "Front door ring", "off"),
    Entity("event.front_door_detection", "Front door smart detection", "2026-12-15T10:00:00.000+00:00",
           ("event_type", "event_types"), ("motion", "person", "vehicle")),
    Entity("device_tracker.delivery_courier", "Delivery courier", "not_home",
           ("courier_name", "friendly_name", "latitude", "longitude")),
    # The gallery's Delivery and Progress topics: a food order and a 3D printer whose entities share a prefix.
    Entity("sensor.food_order_status", "Food order status", "out_for_delivery", ("options",), None, FOOD_ORDER_STATES),
    Entity("sensor.food_eta", "Food ETA", "2026-12-06T12:25:00-05:00"),
    Entity("sensor.food_restaurant", "Food restaurant", "Corner Noodle Bar"),
    Entity("sensor.food_dropoff_pin", "Food dropoff PIN", "3906"),
    Entity("device_tracker.food_courier", "Food courier", "not_home", ("latitude", "longitude")),
    Entity("sensor.printer_print_status", "Printer print status", "running"),
    Entity("sensor.printer_end_time", "Printer end time", "2026-12-06T13:10:00-05:00"),
    Entity("sensor.printer_start_time", "Printer start time", "2026-12-06T10:40:00-05:00"),
    Entity("sensor.printer_print_progress", "Printer print progress", "62"),
    Entity("sensor.printer_task_name", "Printer task name", "Gear housing"),
    Entity("sensor.printer_current_stage", "Printer current stage", "Printing"),
    Entity("camera.printer_camera", "Printer camera", "idle"),
)
ATTRIBUTES = {"device_tracker.delivery_courier": {"latitude": 41.013836, "longitude": -122.39,
                                                  "courier_name": "Marco"},
              "sensor.food_order_status": {"options": list(FOOD_ORDER_STATES)},
              "device_tracker.food_courier": {"latitude": 41.013836, "longitude": -122.39},
              "sensor.printer_print_progress": {"unit_of_measurement": "%"}}
HA_PLAYER = "media_player.kitchen_speaker"
HA_PLAYER_ENTITY = Entity(HA_PLAYER, "Kitchen Speaker", "playing")
HA_PLAYER_ATTRIBUTES = {
    "friendly_name": "Kitchen Speaker", "media_title": "Tidewater", "media_artist": "The Harbor Lights",
    "media_album_name": "Low Tide", "media_content_type": "music", "media_duration": 241, "media_position": 63,
    "app_name": "Kitchen Speaker", "entity_picture": f"/api/media_player_proxy/{HA_PLAYER}?token=fake&cache=1",
}
HA_PLAYER_ART = Path(__file__).parent / "fixtures" / "np" / "art-music.png"


class FakeMediaArt:
    """The player's artwork, from a fixture instead of HA's proxy."""

    async def get(self, entity_id: str, picture: str) -> Image.Image | None:
        from director.now_playing import decode_artwork

        return decode_artwork(HA_PLAYER_ART.read_bytes())


def _utc(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(timezone.utc)


# Recorded history, relative to FIXED_NOW (noon, Dec 6): last evening a delivery ran from 6:41 to
# 7:28 PM (the status said "On the way"), and the courier moved once on the way.
HISTORY = {
    "sensor.delivery_status": (HistoryRecord(_utc("2026-12-05T17:00:00-05:00"), "Delivered", {}),
                               HistoryRecord(_utc("2026-12-05T18:41:00-05:00"), "On the way", {}),
                               HistoryRecord(_utc("2026-12-05T19:28:00-05:00"), "Delivered", {})),
    "sensor.delivery_pin": (HistoryRecord(_utc("2026-12-05T17:00:00-05:00"), "4821", {}),),
    "device_tracker.delivery_courier": (
        HistoryRecord(_utc("2026-12-05T18:41:00-05:00"), "not_home", {"latitude": 41.033745, "longitude": -122.4189}),
        HistoryRecord(_utc("2026-12-05T19:05:00-05:00"), "not_home", {"latitude": 41.013836, "longitude": -122.39})),
}


class FakeHa:
    """Connected, with fixed states; search matches names and IDs like the real client."""

    connected = True
    status = CONNECTED
    home = (41.004081, -122.4014)

    def __init__(self, ha_player: bool = False) -> None:
        self._entities = (*ENTITIES, HA_PLAYER_ENTITY) if ha_player else ENTITIES
        self._attributes = {**ATTRIBUTES, HA_PLAYER: HA_PLAYER_ATTRIBUTES} if ha_player else ATTRIBUTES

    def states(self) -> dict[str, str]:
        return {e.entity_id: e.state for e in self._entities}

    def entity(self, entity_id: str) -> EntityData | None:
        state = self.states().get(entity_id)
        return None if state is None else EntityData(state, MappingProxyType(self._attributes.get(entity_id, {})))

    def add_listener(self, listener: Any) -> Any:
        return lambda: None

    def set_entities(self, entity_ids: Any) -> None:
        pass

    async def search(self, query: str, limit: int = 50, domain: str | None = None) -> list[Entity]:
        q = query.strip().lower()
        hits = [e for e in self._entities if q in e.entity_id.lower() or q in e.name.lower()]
        return [e for e in hits if domain is None or e.entity_id.startswith(domain + ".")][:limit]

    async def history(self, entity_ids: Any, start: datetime, end: datetime, *,
                      attributes: bool, timeout: float | None = None) -> dict[str, tuple[HistoryRecord, ...]]:
        return {e: tuple(r for r in HISTORY.get(e, ()) if r.at < end) for e in entity_ids}

    async def run(self) -> None:
        """Nothing to connect to."""


# The calendars the mocked CalDAV account offers. Birthdays always fails to load, so the error row shows.
CALDAV_FOUND = (("home", "Home", "#1badf8"), ("work", "Work", "#ff9500"), ("birthdays", "Birthdays", None))


def mock_native_calendars():
    """ICS links and CalDAV accounts as the specs' contracts describe them, held in memory: `calendar_sources`
    in the settings, the account check and the status errors. Nothing is fetched. A check with the password
    `wrong` is refused, and a link containing `broken` fails to load."""
    saved: list[dict[str, Any]] = []

    def wire(source: dict[str, Any]) -> dict[str, Any]:
        if source["kind"] == "ics":
            rest = {k: v for k, v in source.items() if k != "url"}
            return {**rest, "host": urlsplit(source["url"]).hostname, "url_set": True}
        return {**{k: v for k, v in source.items() if k != "password"}, "password_set": True}

    def store(patches: list[dict[str, Any]]) -> list[dict[str, Any]]:
        by_id = {s["id"]: s for s in saved}
        out = []
        for i, patch in enumerate(patches):
            old = by_id.get(patch.get("id"), {})
            source = {k: v for k, v in patch.items() if k not in ("host", "url_set", "password_set")}
            source["id"] = patch.get("id") or f"calendar-{len(saved) + i + 1}"
            secret = "url" if source["kind"] == "ics" else "password"
            source[secret] = patch.get(secret) or old.get(secret, "")
            if source["kind"] == "caldav":
                source["calendars"] = [{**c, "id": hashlib.sha256(c["url"].encode()).hexdigest()[:12]}
                                       for c in source["calendars"]]
            out.append(source)
        return out

    def errors() -> dict[str, str]:
        links = {s["id"]: "not found" for s in saved if s["kind"] == "ics" and "broken" in s["url"]}
        picks = {f"{s['id']}/{c['id']}": "not found" for s in saved if s["kind"] == "caldav"
                 for c in s["calendars"] if c["name"] == "Birthdays"}
        return {**links, **picks}

    def with_sources(settings: dict[str, Any]) -> None:
        if saved:
            settings["calendar_sources"] = [wire(s) for s in saved]

    @web.middleware
    async def middleware(request: web.Request, handler: Any) -> web.StreamResponse:
        if request.path == "/api/calendar-sources/caldav/check":
            body = await request.json()
            if body.get("password") == "wrong":
                return web.json_response({"error": "auth failed"}, status=502)
            return web.json_response({"calendars": [
                {"url": f"{body['server'].rstrip('/')}/calendars/{slug}/", "name": name, "color": color}
                for slug, name, color in CALDAV_FOUND]})
        patches = None
        if request.path == "/api/settings" and request.method == "PUT":
            body = await request.json()
            patches = body["settings"].pop("calendar_sources", None)
            request._read_bytes = json.dumps(body).encode()  # the real API doesn't see the mocked key
        response = await handler(request)
        if request.path not in ("/api/settings", "/api/status") or not isinstance(response, web.Response):
            return response
        data = json.loads(response.body)
        if request.path == "/api/status":
            data["calendar_errors"] = {**data.get("calendar_errors", {}), **errors()}
        elif response.status == 200:
            if patches is not None:
                saved[:] = store(patches)
            with_sources(data["settings"])
        elif "current" in data:
            with_sources(data["current"]["settings"])
        return web.json_response(data, status=response.status)

    return middleware


class Unused:
    """Sender and remuxer stand-ins: the e2e runner never starts a show."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"the e2e runner never plays ({name})")


class FakeControl:
    """Status from a real (never-run) Runner over the real settings, so the outlook and sun times
    are true; the commands are only recorded."""

    def __init__(self, runner: Runner, clock: Clock) -> None:
        self._runner = runner
        self._clock = clock
        self.calls: list[str] = []
        self.settings_changes = 0

    def status(self) -> dict[str, Any]:
        return self._runner.status()

    async def play_now(self, source_id: str | None = None, duration_min: int | None = None) -> None:
        self.calls.append("play_now")

    async def stop(self) -> None:
        self.calls.append("stop")

    async def skip_today(self) -> None:
        # The runner never runs here, so apply the skip to its persisted state directly.
        self.calls.append("skip_today")
        now = self._clock.now()
        self._runner._persisted = replace(
            self._runner._persisted, skip_until=next_local_midnight(now, self._runner._tz()))

    async def resume(self) -> None:
        self.calls.append("resume")
        self._runner._clear_pauses()

    def _transition(self, event: Any) -> None:
        ctx = m.Context(now=self._clock.now(), retry=self._runner._settings().retry)
        self._runner._state, _ = m.transition(self._runner._state, event, ctx)

    async def suspend_receiver(self) -> None:
        self.calls.append("suspend_receiver")
        self._transition(m.Suspend())

    async def resume_receiver(self, reconfigured: bool, lost: str | None = None) -> None:
        self.calls.append("resume_receiver")
        self._transition(m.ResumeReceiver(reconfigured, lost))

    def settings_changed(self) -> None:
        self.settings_changes += 1


def boot_receiver(cfg: Config, receiver: str, data_dir: Path) -> ReceiverBoot:
    """Set the data dir up for the mode, then resolve the boot receiver like production does."""
    environ = {"HOMEVIEW_CREDS": "E2E-FAKE-CREDS"} if receiver == "managed" else {}
    if receiver == "configured":
        save(data_dir, SAVED_RECEIVER, Credentials("E2E-FAKE-CREDS"))
    return resolve_receiver(cfg, environ, data_dir)


async def build_app(cfg: Config, web_root: Path, jpeg: bytes, clock: Clock | None = None,
                    boot: ReceiverBoot | None = None, seeded: bool = False,
                    ha_player: bool = False) -> web.Application:
    clock = clock or SystemClock()
    boot = boot or ReceiverBoot(managed=False, runtime=None)
    store = SettingsStore(cfg.resolved_settings_path, cfg)
    ha = FakeHa(ha_player)
    apple_tvs = AppleTvStore(Path(cfg.state_path).parent)
    atv_pyatv = fake_apple_tvs()
    if seeded:
        seed_apple_tv(apple_tvs)
        atv_pyatv.app = SEEDED_APPS[0]
    boundary = PyatvAppleTvs(scan=atv_pyatv.scan, pair=atv_pyatv.pair, connect=atv_pyatv.connect, environ={}, timeout=1)
    icons, icon_tasks = build_icons(cfg, store, apple_tvs, clock, fake_app_store())
    # The runner never runs here, so nothing needs waking when what's playing changes.
    now_playing = NowPlayingService(apple_tvs, boundary, clock, lambda: None,
                                    on_app=lambda bundle_id: icons.prefetch([bundle_id]))
    ha_now_playing = HaNowPlaying(ha, FakeMediaArt(), clock, lambda: None, lambda: store.current().ha_players())
    hub = NowPlayingHub(now_playing, ha_now_playing)
    runner = Runner(
        tz=lambda: cfg.location.zone, sender=Unused(), source_remuxers=Unused(), splicer=Unused(),  # type: ignore[arg-type]
        store=StateStore(cfg.state_path), clock=clock, settings=store.current,
        sun=AstralSun(lambda: cfg.location), ha=ha, configured=boot.runtime is not None, now_playing=hub,
    )
    control = FakeControl(runner, clock)
    snapshots = SnapshotCache(FakeGrabber(jpeg), clock)
    # The wizard plays its test card on a fake sender and remuxer; nothing reaches a receiver.
    slot = ReceiverSlot(lambda _runtime: FakeSender(), cfg.hls.url_for)
    await slot.apply(boot.runtime)
    tz = cfg.location.zone

    def new_renderer():
        return with_header(CardRenderer(1088, tz), tz)

    renderer = new_renderer()
    np_kit = NowPlayingKit(live=hub, renderer=lambda: with_header(NowPlayingRenderer(1088, tz), tz),
                           preview=with_header(NowPlayingRenderer(1088, tz), tz), icons=icons.icon_for)

    def test_card_info() -> TestCardInfo | None:
        runtime = slot.current
        return None if runtime is None else TestCardInfo(runtime.device.client_name, runtime.bind_ip)

    # Real card previews; no picture source or tiles, so nothing reaches the network.
    kit = CardKit(renderer=renderer, ha=ha, images=None, tiles=None, clock=clock,
                  settings=store.current, key_env=None, environ={},
                  test_card=lambda: test_card_feed(new_renderer(), clock, cfg.location.zone, test_card_info),
                  new_renderer=new_renderer,
                  new_header_renderer=lambda: with_header(TransparentOverlay(), tz),
                  now_playing=np_kit)
    pyatv = FakePyatv(list(FAKE_DEVICES), pin=PAIRING_PIN, credentials="E2E-FAKE-CREDS")
    gate = PairingGate(clock)  # one pairing at a time, as in production
    setup = ReceiverSetup(
        runner=control, slot=slot, receivers=PyatvReceivers(scan=pyatv.scan, pair=pyatv.pair, environ={}),
        save=lambda record, creds: save(Path(cfg.state_path).parent, record, creds), clock=clock,
        remuxer=FakeRemuxer(), addresses=lambda: list(HOST_ADDRESSES), managed=boot.managed,
        fixed_bind_ip=cfg.hls.bind_ip, gate=gate)
    apple_tv_setup = AppleTvSetup(gate, boundary, apple_tvs, now_playing)
    app = build_api_app(control, cfg.resolved_allowed_hosts)
    install_receiver(app, setup)
    install_apple_tvs(app, apple_tv_setup, now_playing, apple_tvs, store.current)
    install_ha_players(app, ha_now_playing)

    async def teams_fetch(league: str) -> bytes:  # the recorded ESPN team lists, never the network
        return sports_fixture(f"{league}_teams")

    install_sports(app, TeamsDirectory(teams_fetch, clock))

    def after_save() -> None:
        icons.settings_saved()
        ha_now_playing.reconcile()
    install_v2(app, control, ApiV2(cfg, store, snapshots, web_root, "e2e", ha, card_kit=kit,
                                   card_snapshots=CardSnapshots(kit, clock),
                                   card_replay=CardReplay(kit, HistoryCache(ha, clock), clock, lambda: cfg.location.zone),
                                   receiver=setup.committed, apple_tvs=lambda: apple_tvs.library.ids,
                                   after_save=after_save))
    install_app_icons(app, icons, lambda: reported_apps(apple_tvs, ha_now_playing.players))
    app.middlewares.append(mock_native_calendars())

    async def apple_tv_links(_app: web.Application):
        now_playing.start()
        ha_now_playing.start()
        icons.start()
        yield
        await ha_now_playing.close()
        await icon_tasks.close()
        await apple_tv_setup.close()
        await now_playing.close()
        await gate.close()

    app.cleanup_ctx.append(apple_tv_links)
    return app


async def serve(args: argparse.Namespace) -> None:
    data_dir = Path(args.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "settings.json").unlink(missing_ok=True)
    (data_dir / "state.json").unlink(missing_ok=True)
    for name in ("receiver.json", "airplay-creds", LIBRARY_FILE):
        (data_dir / name).unlink(missing_ok=True)
    shutil.rmtree(data_dir / CREDS_DIR, ignore_errors=True)
    shutil.rmtree(data_dir / "app-icons", ignore_errors=True)
    cfg = make_config(data_dir, args.port, args.receiver)
    app = await build_app(cfg, Path(args.web_root), Path(args.frame).read_bytes(),
                          FixedClock(datetime.fromisoformat(args.now)), boot_receiver(cfg, args.receiver, data_dir),
                          seeded=args.seed_apple_tv, ha_player=args.seed_ha_player)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", args.port).start()
    print(f"e2e server on http://localhost:{args.port}", flush=True)
    await asyncio.Event().wait()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web-root", required=True)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--port", type=int, default=8793)
    parser.add_argument("--frame", default=str(DEFAULT_FRAME), help="JPEG the fake source returns")
    parser.add_argument("--now", default=FIXED_NOW, help="ISO instant the server's clock is frozen at")
    parser.add_argument("--receiver", choices=RECEIVER_MODES, default="configured",
                        help="how the receiver is set up at boot (default %(default)s)")
    parser.add_argument("--seed-apple-tv", action="store_true",
                        help="start with Living Room Apple TV paired, having reported two apps")
    parser.add_argument("--seed-ha-player", action="store_true",
                        help="add Kitchen Speaker, an HA media player that is playing, to the canned HA")
    try:
        asyncio.run(serve(parser.parse_args()))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
