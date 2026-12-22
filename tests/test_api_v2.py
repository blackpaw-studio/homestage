"""Web UI API: settings, snapshot, status, Origin check and static files."""

import asyncio
import json
import logging
from datetime import datetime, timezone

import pytest
from PIL import Image

from director.api import STATUS_FIELDS, build_api_app
from director.api_v2 import ApiV2, install_v2
from director.ha import Entity, HaUnavailable, HistoryRecord
from director.map_tiles import DEFAULT_ATTRIBUTION, DEFAULT_URL_TEMPLATE
from director.settings_store import SettingsStore
from director.snapshot import GrabFailed, GrabTimeout, Snapshot, SnapshotCache
from tests.fakes import FakeClock, settle
from tests.test_api import FakeControl
from tests.test_settings import CROP, FRAME, HA, SKY_URL, make_cfg, rule, source

T = datetime(2026, 6, 21, 23, 45, tzinfo=timezone.utc)
CFG = make_cfg()
JPEG = b"\xff\xd8fake-jpeg\xff\xd9"


CURRENT = {"rule_id": "golden-hour", "rule_name": "Golden hour", "source_id": "camera",
           "source_name": "Camera", "start": T, "until": None}


class V2Control(FakeControl):
    def __init__(self) -> None:
        super().__init__()
        self.settings_changes = 0

    def status(self) -> dict:
        return {**super().status(), "enabled": True,
                "sunset_today": T, "sunset_tomorrow": T, "retry_at": T, "session_started_at": T,
                "last_show": {"ended_at": T, "reason": "window_closed", "rule_id": "golden-hour",
                              "source_id": "camera"},
                "backoff_cause": "skipped", "error_at": T,
                "current": CURRENT, "next": {"rule_id": "noise", "rule_name": "Noise", "at": None},
                "ha": "connected", "skip_until": T, "weather": {"alerts": "ok", "rain": "waiting"},
                "calendar_errors": {"calendar.family": "not found"},
                "paused": {"skip_until": T, "suppressed": [{"rule_id": "noise", "rule_name": "Noise", "until": T}]}}

    def settings_changed(self) -> None:
        self.settings_changes += 1


class FakeHa:
    def __init__(self, status="connected") -> None:
        self.status = status
        self.entity_sets: list[frozenset] = []
        self.catalog: list[Entity] | None = [Entity(f"sensor.s{i:02}", f"Sensor {i}", "1") for i in range(60)]
        self.queries: list[tuple[str, int]] = []

    def set_entities(self, ids) -> None:
        self.entity_sets.append(frozenset(ids))

    connected = True
    home = None
    history_records: dict = {}

    def entity(self, entity_id):
        return None

    async def history(self, entity_ids, start, end, *, attributes, timeout=None):
        if not self.connected:
            raise HaUnavailable("Home Assistant isn't connected")
        return {e: tuple(r for r in self.history_records.get(e, ()) if r.at < end) for e in entity_ids}

    def add_listener(self, listener):
        return lambda: None

    async def search(self, query: str, limit: int = 50, domain: str | None = None) -> list[Entity]:
        self.queries.append((query, limit) if domain is None else (query, limit, domain))
        if self.catalog is None:
            raise HaUnavailable("no list")
        hits = [e for e in self.catalog if query.lower() in e.entity_id]
        return [e for e in hits if domain is None or e.entity_id.startswith(domain + ".")][:limit]


class FakeGrabber:
    def __init__(self, size=FRAME) -> None:
        self.calls: list[str] = []
        self.size = size
        self.error: Exception | None = None
        self.gate: asyncio.Future | None = None

    async def grab(self, url: str) -> Snapshot:
        self.calls.append(url)
        if self.gate is not None:
            await self.gate
        if self.error is not None:
            raise self.error
        return Snapshot(JPEG, self.size)


class FakeLive:
    """The Now Playing service: the Living Room is idle."""

    def state(self, device_id):
        from director.now_playing_state import NpState

        return NpState(status="connected", play_state="idle") if device_id == "living-room" else None

    def artwork(self, device_id):
        return None

    def name(self, device_id):
        return "Living Room" if device_id == "living-room" else None

    def add_listener(self, listener):
        return lambda: None


class FakePictures:
    """Stands in for HaImages and HaCamera: one picture (or None, a failed fetch) for any entity."""

    def __init__(self) -> None:
        self.picture = Image.new("RGB", (1280, 720), (30, 60, 90))
        self.requests: list[str] = []

    async def get(self, entity_id, state_key):
        self.requests.append(entity_id)
        return self.picture

    async def snapshot(self, entity_id):
        self.requests.append(entity_id)
        return self.picture


class Env:
    def __init__(self, tmp_path, web_root=None) -> None:
        self.control = V2Control()
        self.store = SettingsStore(tmp_path / "settings.json", CFG)
        self.grabber = FakeGrabber()
        self.cache = SnapshotCache(self.grabber, FakeClock(T))
        self.path = tmp_path / "settings.json"
        self.web_root = web_root
        self.ha = FakeHa()
        self.environ: dict[str, str] = {}
        self.cfg = CFG
        self.apple_tv_ids = frozenset({"living-room"})
        self.saves = 0
        self.pictures = FakePictures()

    def _saved(self) -> None:
        self.saves += 1

    def app(self):
        from director.card.history import HistoryCache
        from director.card.render import CardRenderer
        from director.card.replay import CardReplay
        from director.card.service import CardKit
        from director.card.snapshots import CardSnapshots

        clock = FakeClock(T)
        from director.card.np_render import NowPlayingRenderer
        from director.card.service import NowPlayingKit

        tz = self.cfg.location.zone
        kit = CardKit(renderer=CardRenderer(1088, tz), ha=self.ha, images=self.pictures, camera=self.pictures, tiles=None,
                      clock=clock, settings=self.store.current,
                      key_env=None if self.cfg.map_tiles is None else self.cfg.map_tiles.key_env,
                      environ=self.environ,
                      now_playing=NowPlayingKit(live=FakeLive(), renderer=lambda: NowPlayingRenderer(1088, tz),
                                                preview=NowPlayingRenderer(1088, tz)))
        self.card_snapshots = CardSnapshots(kit, clock)
        self.card_replay = CardReplay(kit, HistoryCache(self.ha, clock), clock, lambda: self.cfg.location.zone)
        app = build_api_app(self.control)
        install_v2(app, self.control, ApiV2(self.cfg, self.store, self.cache, self.web_root, "1.2.3", self.ha,
                                            card_kit=kit, card_snapshots=self.card_snapshots,
                                            card_replay=self.card_replay, apple_tvs=lambda: self.apple_tv_ids,
                                            after_save=self._saved,
                                            weather_check=getattr(self, "weather_check", None)))
        return app


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


@pytest.fixture
async def client(aiohttp_client, env):
    return await aiohttp_client(env.app())


def body(version=0, **settings):
    from director.settings import from_config, to_dict

    base = to_dict(from_config(CFG))
    return {"settings_version": version, "settings": {**base, **settings}}


def harbor(**changes) -> dict:
    return {**source("camera", crop={"x": 200, "y": 0, "size": 1440}), **changes}


def with_harbor(version=0, **changes) -> dict:
    return body(version, sources=[harbor(**changes)])


async def put(client, payload, **kw):
    kw.setdefault("headers", {"Content-Type": "application/json"})
    return await client.put("/api/settings", data=json.dumps(payload), **kw)


# ---- GET /api/settings -------------------------------------------------------

async def test_get_settings_has_the_contract_shape(client):
    data = await (await client.get("/api/settings")).json()
    assert data["settings_version"] == 0
    assert data["settings"] == {
        "enabled": True, "retry_count": 3,
        "sources": [{"id": "camera", "name": "Camera", "kind": "stream", "url": CFG.source_url,
                     "crop": {"x": 200, "y": 0, "size": 1440}}],
        "rules": [{"id": "golden-hour", "name": "Golden hour", "enabled": True, "source_id": "camera",
                   "trigger": {"type": "sun", "event": "sunset", "start_offset_min": -45, "end_offset_min": 15},
                   "active_hours": None}],
        "map_tiles": {"url_template": DEFAULT_URL_TEMPLATE, "attribution": DEFAULT_ATTRIBUTION,
                      "api_key_set": False},
        "icon_storefront": "us",
    }
    assert "api_key" not in data["settings"]["map_tiles"]
    assert data["info"] == {
        "device_name": "HomeView", "device_ip": "192.168.1.50",
        "output_size": {"w": 1088, "h": 1088},
        "location": {"lat": 41.004081, "lon": -122.4014, "tz": "America/Los_Angeles"},
        "location_source": "config",
        "location_default": {"lat": 41.004081, "lon": -122.4014, "tz": "America/Los_Angeles"},
        "frame_sizes": {"camera": None},
        "ha": "connected",
        "ha_host": None,
        "map_tiles_default": {"url_template": DEFAULT_URL_TEMPLATE, "attribution": DEFAULT_ATTRIBUTION},
        "map_key_from_env": False,
        "rotate_interval_effective_s": 300,
    }


async def test_info_reports_a_saved_location_as_effective_and_keeps_the_config_default(client):
    moved = {"lat": 41.2, "lon": -122.6, "tz": "America/Denver"}
    assert (await put(client, body(0, location=moved))).status == 200
    data = await (await client.get("/api/settings")).json()
    assert data["settings"]["location"] == moved
    assert data["info"]["location"] == moved and data["info"]["location_source"] == "settings"
    assert data["info"]["location_default"]["tz"] == "America/Los_Angeles"
    assert (await put(client, body(1, location=None))).status == 200
    info = (await (await client.get("/api/settings")).json())["info"]
    assert info["location_source"] == "config" and info["location"] == info["location_default"]


async def test_info_reports_the_stored_interval_as_the_effective_one(client):
    resp = await put(client, body(0, rotate_interval_s=15))
    assert resp.status == 200
    info = (await (await client.get("/api/settings")).json())["info"]
    assert info["rotate_interval_effective_s"] == 15 and "rotate_interval_clamped" not in info


async def test_put_with_both_interval_keys_is_rejected_and_the_legacy_key_alone_is_converted(client):
    both = await put(client, body(0, rotate_interval_s=30, rotate_interval_min=2))
    assert both.status == 422 and "rotate_interval_s" in (await both.json())["fields"]
    legacy = await put(client, body(0, rotate_interval_min=2))
    assert legacy.status == 200
    assert (await legacy.json())["settings"]["rotate_interval_s"] == 120


def test_info_names_the_home_assistant_host_but_not_its_path_or_token_env(tmp_path):
    from director.api_v2 import ApiV2, settings_response
    from director.config import HaConfig

    cfg = CFG.model_copy(update={"ha": HaConfig(url="https://ha.lan:8123/base", token_env="SECRET_ENV")})
    deps = ApiV2(cfg, SettingsStore(tmp_path / "s.json", cfg), SnapshotCache(FakeGrabber(), FakeClock(T)),
                 None, "1", FakeHa())
    info = settings_response(deps)["info"]
    assert info["ha_host"] == "ha.lan:8123" and "SECRET_ENV" not in str(info)


async def test_info_never_exposes_credentials_or_bind_addresses(client):
    text = await (await client.get("/api/settings")).text()
    assert "192.168.1.10" not in text and "identifier" not in text.lower()


# ---- PUT /api/settings -------------------------------------------------------

async def test_put_round_trips_persists_and_wakes_the_runner(client, env):
    golden = rule("golden-hour", trigger={"type": "sun", "event": "sunset", "start_offset_min": 10,
                                          "end_offset_min": 30})
    resp = await put(client, body(0, enabled=False, retry_count=5, rules=[golden]))
    assert resp.status == 200
    saved = await resp.json()
    assert saved["settings_version"] == 1 and saved["settings"]["enabled"] is False
    assert env.control.settings_changes == 1 and env.saves == 1
    assert json.loads(env.path.read_text())["settings"]["retry_count"] == 5
    again = await (await client.get("/api/settings")).json()
    assert again == saved
    assert env.store.current().rules[0].trigger.start_offset_min == 10
    assert json.loads(env.path.read_text())["schema"] == 2


async def test_an_any_of_rule_round_trips_through_put_and_get(client, env):
    trigger = {**HA, "match": {"any_of": ["out_for_delivery", "arriving_soon"]}}
    resp = await put(client, body(0, rules=[rule("golden-hour"), rule(None, name="Order", trigger=trigger)]))
    assert resp.status == 200, await resp.text()
    again = await (await client.get("/api/settings")).json()
    assert again["settings"]["rules"][1]["trigger"]["match"] == {"any_of": ["out_for_delivery", "arriving_soon"]}
    assert json.loads(env.path.read_text())["settings"]["rules"][1]["trigger"]["match"]["any_of"] == [
        "out_for_delivery", "arriving_soon"]


async def test_a_save_resubscribes_ha_to_the_rules_entities(client, env):
    resp = await put(client, body(0, rules=[rule("golden-hour"), rule(None, name="Noise", trigger=HA)]))
    assert resp.status == 200
    assert env.ha.entity_sets == [frozenset({"binary_sensor.noise"})]


async def test_stale_put_gets_409_with_the_current_settings(client, env):
    await put(client, body(0, enabled=False))
    resp = await put(client, body(0, enabled=True))
    assert resp.status == 409
    data = await resp.json()
    assert data["error"] == "stale"
    assert data["current"]["settings_version"] == 1 and data["current"]["settings"]["enabled"] is False
    assert env.control.settings_changes == 1


async def test_invalid_put_gets_422_with_a_field_map_and_changes_nothing(client, env):
    resp = await put(client, body(0, retry_count=11, sources=[harbor(url="ftp://x")],
                                  rules=[rule("golden-hour"), rule(None, source_id="nope")]))
    assert resp.status == 422
    data = await resp.json()
    assert data["error"] == "invalid"
    assert set(data["fields"]) == {"retry_count", "sources.0.url", "rules.1.source_id"}
    assert env.store.version == 0 and not env.path.exists()


EXPIRING = {**HA, "match": {"any_of": ["out_for_delivery"]}, "hold_after_min": 5, "max_min": None,
            "expires": {"entity": "sensor.order_eta", "attribute": "eta", "after_min": 5}}


async def test_a_rule_with_an_expiry_is_saved_and_echoed(client, env):
    resp = await put(client, body(0, rules=[rule("golden-hour"), rule(None, name="Food", trigger=EXPIRING)]))
    assert resp.status == 200, await resp.text()
    saved = (await (await client.get("/api/settings")).json())["settings"]["rules"][1]
    assert saved["trigger"]["expires"] == EXPIRING["expires"]


async def test_a_bad_expiry_is_422_at_its_field(client, env):
    bad = {**EXPIRING, "expires": {**EXPIRING["expires"], "after_min": 1441}}
    resp = await put(client, body(0, rules=[rule("golden-hour"), rule(None, name="Food", trigger=bad)]))
    assert resp.status == 422
    assert "rules.1.trigger.expires.after_min" in (await resp.json())["fields"]


async def test_an_ha_event_rule_on_another_domain_is_rejected_in_the_invalid_shape(client, env):
    trigger = {"type": "ha_event", "entity_id": "sensor.x", "event_types": None, "show_for_s": 30}
    resp = await put(client, body(0, rules=[rule("golden-hour"), rule(None, name="Bell", trigger=trigger)]))
    assert resp.status == 422
    data = await resp.json()
    assert data["error"] == "invalid" and any(k.startswith("rules.1.trigger") for k in data["fields"])
    assert env.store.version == 0


@pytest.mark.parametrize("payload", [
    {"settings": {}},
    {"settings_version": "0", "settings": {}},
    {"settings_version": 0},
    {"settings_version": 0, "settings": {"enabled": "yes"}},
])
async def test_malformed_put_body_gets_422(client, payload):
    resp = await put(client, payload)
    assert resp.status == 422 and (await resp.json())["fields"]


@pytest.mark.parametrize("raw", ["{nope", "[]", '"s"'])
async def test_unparseable_put_body_gets_400(client, raw):
    resp = await client.put("/api/settings", data=raw, headers={"Content-Type": "application/json"})
    assert resp.status == 400


async def test_put_requires_a_json_content_type(client, env):
    resp = await client.put("/api/settings", data=json.dumps(body()),
                            headers={"Content-Type": "text/plain"})
    assert resp.status == 415
    assert env.store.version == 0


async def test_oversized_put_is_rejected(client):
    resp = await client.put("/api/settings", data=b"x" * (200 * 1024),
                            headers={"Content-Type": "application/json"})
    assert resp.status == 413


async def test_crop_change_with_unknown_frame_probes_once_and_remembers(client, env):
    resp = await put(client, with_harbor(0, crop=dict(CROP)))
    assert resp.status == 200 and len(env.grabber.calls) == 1
    assert (await resp.json())["info"]["frame_sizes"] == {"camera": {"w": 2560, "h": 1440}}
    resp = await put(client, with_harbor(1, crop=dict(CROP)))
    assert resp.status == 200
    resp = await put(client, with_harbor(2, crop={"x": 600, "y": 100, "size": 1000}))
    assert resp.status == 200 and len(env.grabber.calls) == 1  # the memo answers; no new probe


async def test_enabled_or_retry_only_save_never_probes(client, env):
    resp = await put(client, body(0, enabled=False, retry_count=7))
    assert resp.status == 200 and env.grabber.calls == []


async def test_crop_past_the_probed_frame_is_422(client, env):
    resp = await put(client, with_harbor(0, crop={"x": 1562, "y": 0, "size": 1000}))
    assert resp.status == 422 and "frame" in (await resp.json())["fields"]["sources.0.crop"]
    assert env.store.version == 0


async def test_changed_url_is_probed_and_the_crop_checked_against_its_frame(client, env):
    env.grabber.size = (800, 600)
    resp = await put(client, with_harbor(0, url="https://small.example/x.m3u8"))
    assert resp.status == 422  # the existing 1440 px crop doesn't fit an 800x600 source
    assert env.grabber.calls == ["https://small.example/x.m3u8"]
    resp = await put(client, with_harbor(0, url="https://small.example/x.m3u8", crop={"x": 0, "y": 0, "size": 600}))
    assert resp.status == 200 and len(env.grabber.calls) == 1


async def test_a_two_source_save_probes_only_the_changed_source(client, env):
    sky = source(None, name="Sky", url=SKY_URL, crop={"x": 0, "y": 0, "size": 1000})
    resp = await put(client, body(0, sources=[harbor(), sky]))
    assert resp.status == 200 and env.grabber.calls == [SKY_URL]
    data = await resp.json()
    assert data["info"]["frame_sizes"] == {"camera": None, "sky": {"w": 2560, "h": 1440}}


async def test_too_many_sources_is_422_without_probing_any_of_them(client, env):
    many = [source(None, name=f"Cam {i}", url=f"https://cam{i}.example/x.m3u8", crop={"x": 0, "y": 0, "size": 100})
            for i in range(20)]
    resp = await put(client, body(0, sources=[harbor(), *many]))
    assert resp.status == 422 and "sources" in (await resp.json())["fields"]
    assert env.grabber.calls == []


async def test_a_cheap_field_error_is_422_before_any_probe(client, env):
    sky = source(None, name="Sky", url=SKY_URL, crop={"x": 0, "y": 0, "size": 1000})
    rules = body()["settings"]["rules"]
    bad_rule = {**rules[0], "id": None, "name": "Orphan", "source_id": "nowhere"}
    resp = await put(client, body(0, sources=[harbor(), sky], rules=[*rules, bad_rule]))
    assert resp.status == 422 and "rules.1.source_id" in (await resp.json())["fields"]
    assert env.grabber.calls == []


async def test_a_new_source_without_a_crop_needs_no_probe(client, env):
    resp = await put(client, body(0, sources=[harbor(), source(None, name="Sky", url=SKY_URL)]))
    assert resp.status == 200 and env.grabber.calls == []
    assert [s["id"] for s in (await resp.json())["settings"]["sources"]] == ["camera", "sky"]


async def test_removing_a_source_still_in_use_is_409_naming_the_rules(client, env):
    sky = source(None, name="Sky", url=SKY_URL)
    resp = await put(client, body(0, sources=[harbor(), sky],
                                  rules=[rule("golden-hour"), rule(None, name="Noise", source_id="sky", trigger=HA)]))
    assert resp.status == 200
    resp = await put(client, body(1, sources=[harbor()],
                                  rules=[rule("golden-hour"), rule("noise", name="Noise", source_id="sky", trigger=HA)]))
    assert resp.status == 409
    assert await resp.json() == {"error": "source_in_use", "source_id": "sky", "rules": ["Noise"]}
    assert env.store.version == 1


async def test_probe_failure_is_a_422_that_does_not_echo_the_url(client, env):
    env.grabber.error = GrabFailed("ffmpeg exited 1")
    url = "https://user:pw@cam.example/x.m3u8"
    resp = await put(client, with_harbor(0, url=url, crop=dict(CROP)))
    assert resp.status == 422
    text = await resp.text()
    assert "pw" not in text and "frame" in json.loads(text)["fields"]["sources.0.crop"]
    assert env.store.version == 0


async def test_concurrent_puts_on_one_version_save_exactly_one(client, env):
    env.grabber.gate = asyncio.get_running_loop().create_future()
    first = asyncio.create_task(put(client, with_harbor(0, crop=dict(CROP))))
    second = asyncio.create_task(put(client, body(0, enabled=False, sources=[harbor(crop=dict(CROP))])))
    await settle()
    env.grabber.gate.set_result(None)
    statuses = sorted(r.status for r in await asyncio.gather(first, second))
    assert statuses == [200, 409] and env.store.version == 1 and len(env.grabber.calls) == 1


async def test_disk_failure_is_a_500_and_keeps_the_old_settings(aiohttp_client, tmp_path):
    def failing_writer(fh, text):
        raise OSError("disk full")

    env = Env(tmp_path)
    env.store = SettingsStore(env.path, CFG, writer=failing_writer)
    client = await aiohttp_client(env.app())
    resp = await put(client, body(0, enabled=False))
    assert resp.status == 500 and (await resp.json())["error"] == "save_failed"
    assert env.store.current().enabled is True and env.control.settings_changes == 0


async def test_a_save_over_an_unreadable_settings_file_is_423_names_the_file_and_leaves_it_alone(aiohttp_client, tmp_path):
    content = json.dumps({"version": 3, "schema": 2, "settings": {"from_a_newer_build": 1}})
    (tmp_path / "settings.json").write_text(content)
    env = Env(tmp_path)
    client = await aiohttp_client(env.app())
    resp = await put(client, body(0, enabled=False))
    data = await resp.json()
    assert resp.status == 423 and data["error"] == "settings_unreadable"
    assert str(tmp_path / "settings.json") in data["message"] and "blocked" in data["message"]
    assert (tmp_path / "settings.json").read_text() == content
    assert env.control.settings_changes == 0 and env.saves == 0


# ---- Origin check ------------------------------------------------------------

async def test_foreign_origin_is_forbidden_on_every_mutating_route(client, env):
    evil = {"Origin": "https://evil.example"}
    assert (await put(client, body(0), headers={**evil, "Content-Type": "application/json"})).status == 403
    for path in ("/play-now", "/stop", "/skip-today", "/resume"):
        assert (await client.post(path, headers=evil)).status == 403
    assert env.control.calls == [] and env.store.version == 0


async def test_null_origin_is_forbidden(client):
    assert (await client.post("/stop", headers={"Origin": "null"})).status == 403


async def test_missing_and_matching_origins_are_allowed(client, env):
    assert (await client.post("/stop")).status == 200  # curl: no Origin, no body, no content type
    host = f"{client.host}:{client.port}"
    assert (await client.post("/skip-today", headers={"Origin": f"http://{host}"})).status == 200
    assert env.control.calls == ["stop", "skip_today"]


async def test_resume_calls_control_and_returns_the_api_status_shape(client, env):
    assert (await client.post("/resume", headers={"Origin": "null"})).status == 403
    resp = await client.post("/resume")
    assert resp.status == 200 and env.control.calls == ["resume"]
    assert await resp.json() == await (await client.get("/api/status")).json()


async def test_origin_check_does_not_apply_to_reads(client):
    assert (await client.get("/api/settings", headers={"Origin": "https://evil.example"})).status == 200


# ---- snapshot ----------------------------------------------------------------

CARD_SOURCE = {"id": None, "name": "Delivery", "kind": "card",
               "card": {"title": "Delivery", "fields": [{"label": "PIN", "entity_id": "sensor.pin", "attribute": None}],
                        "highlight_field": 0, "image_entity": None, "map": None}}


async def test_a_card_source_saves_without_a_probe_and_has_no_frame_size(client, env):
    resp = await put(client, body(0, sources=[harbor(), CARD_SOURCE]))
    assert resp.status == 200 and env.grabber.calls == []
    data = await resp.json()
    assert data["settings"]["sources"][1] == {**CARD_SOURCE, "id": "delivery"}
    assert data["info"]["frame_sizes"] == {"camera": None, "delivery": None}
    data = await (await client.get("/api/settings")).json()
    assert data["settings"]["sources"][1]["kind"] == "card"


async def test_card_layouts_round_trip_and_serialize_only_their_own_block(client, env):
    fields = [{"label": label, "entity_id": f"sensor.washer_{label.lower()}", "attribute": None}
              for label in ("Done", "Cycle")]
    base = {"title": "Laundry", "fields": fields, "highlight_field": None, "image_entity": None, "map": None}
    progress = {**base, "layout": "progress", "progress": {"end": 0, "start": None, "percent": None, "details": [1]}}
    delivery = {**base, "layout": "delivery",
                "delivery": {"roles": {"status": 1, "eta": 0, "origin": None, "pin": None}, "status_phases": {}}}
    sources = [harbor(), {**CARD_SOURCE, "name": "Washer", "card": progress},
               {**CARD_SOURCE, "name": "Courier", "card": delivery}, {**CARD_SOURCE, "name": "Plain"}]
    assert (await put(client, body(0, sources=sources))).status == 200
    saved = (await (await client.get("/api/settings")).json())["settings"]["sources"]
    assert saved[1]["card"] == progress
    assert saved[2]["card"] == delivery  # no "progress": null
    assert saved[3] == {**CARD_SOURCE, "id": "plain", "name": "Plain"}  # info keeps its pre-layout shape


async def test_a_progress_card_with_a_camera_image_round_trips(client, env):
    fields = [{"label": "Done", "entity_id": "sensor.print_end", "attribute": None}]
    card = {"title": "Print", "fields": fields, "highlight_field": None, "image_entity": "camera.printer", "map": None,
            "layout": "progress", "progress": {"end": 0, "start": None, "percent": None, "details": []}}
    assert (await put(client, body(0, sources=[harbor(), {**CARD_SOURCE, "name": "Print", "card": card}]))).status == 200
    saved = (await (await client.get("/api/settings")).json())["settings"]["sources"]
    assert saved[1]["card"] == card


PRINT_FIELDS = [{"label": "Done", "entity_id": "sensor.print_end", "attribute": None}]


def print_card(**changes) -> dict:
    return {"title": "Print", "fields": PRINT_FIELDS, "highlight_field": None, "image_entity": "image.printer_still",
            "map": None, "layout": "progress", "progress": {"end": 0, "start": None, "percent": None, "details": []},
            **changes}


async def test_an_image_crop_round_trips_and_a_card_without_one_serialises_as_before(client, env):
    cropped = print_card(image_crop={"x": 40, "y": 20, "size": 600})
    sources = [harbor(), {**CARD_SOURCE, "name": "Cropped", "card": cropped},
               {**CARD_SOURCE, "name": "Plain", "card": print_card()}]
    resp = await put(client, body(0, sources=sources))
    assert resp.status == 200, await resp.text()
    saved = (await (await client.get("/api/settings")).json())["settings"]["sources"]
    assert saved[1]["card"] == cropped
    assert saved[2]["card"] == print_card() and "image_crop" not in saved[2]["card"]
    assert env.grabber.calls == []  # a picture is measured through HA, never grabbed like a stream URL


async def test_an_image_crop_is_checked_against_the_pictures_size(client, env):
    for entity in ("image.printer_still", "camera.printer"):
        card = print_card(image_entity=entity, image_crop={"x": 700, "y": 0, "size": 600})
        resp = await put(client, body(0, sources=[harbor(), {**CARD_SOURCE, "name": "Print", "card": card}]))
        assert resp.status == 422
        assert "1280x720" in (await resp.json())["fields"]["sources.1.card.image_crop"]
        assert env.pictures.requests[-1] == entity


async def test_an_image_crop_cannot_be_checked_while_the_picture_is_unavailable(client, env):
    env.pictures.picture = None
    card = print_card(image_crop={"x": 0, "y": 0, "size": 600})
    resp = await put(client, body(0, sources=[harbor(), {**CARD_SOURCE, "name": "Print", "card": card}]))
    assert resp.status == 422
    assert "picture" in (await resp.json())["fields"]["sources.1.card.image_crop"]


async def test_the_picture_endpoint_serves_a_jpeg_with_its_source_size(client, env):
    import io

    for entity in ("image.printer_still", "camera.printer"):
        resp = await client.get(f"/api/ha/picture?entity_id={entity}")
        assert resp.status == 200 and resp.content_type == "image/jpeg"
        assert (resp.headers["X-Source-Width"], resp.headers["X-Source-Height"]) == ("1280", "720")
        assert resp.headers["Cache-Control"] == "no-store"
        assert Image.open(io.BytesIO(await resp.read())).size == (1280, 720)


@pytest.mark.parametrize("query", ["", "?entity_id=sensor.x", "?entity_id=camera.Bad", "?entity_id=camera.a/b"])
async def test_the_picture_endpoint_takes_only_image_and_camera_entities(client, env, query):
    resp = await client.get(f"/api/ha/picture{query}")
    assert resp.status == 400 and env.pictures.requests == []


async def test_the_picture_endpoint_reports_an_unavailable_picture(client, env):
    env.pictures.picture = None
    assert (await client.get("/api/ha/picture?entity_id=camera.printer")).status == 502


async def test_a_card_snapshot_is_a_jpeg_at_the_output_size_without_a_stream_grab(client, env):
    import io

    from PIL import Image

    await put(client, body(0, sources=[harbor(), CARD_SOURCE]))
    resp = await client.get("/api/snapshot?source_id=delivery")
    assert resp.status == 200 and resp.content_type == "image/jpeg"
    assert resp.headers["Cache-Control"] == "no-store"
    assert (resp.headers["X-Source-Width"], resp.headers["X-Source-Height"]) == ("1088", "1088")
    image = Image.open(io.BytesIO(await resp.read()))
    assert image.format == "JPEG" and image.size == (1088, 1088)
    assert env.grabber.calls == []


async def test_a_save_shows_the_edited_card_in_the_next_snapshot_at_once(client, env):
    await put(client, body(0, sources=[harbor(), CARD_SOURCE]))
    first = await (await client.get("/api/snapshot?source_id=delivery")).read()
    edited = {**CARD_SOURCE, "id": "delivery", "card": {**CARD_SOURCE["card"], "title": "Groceries"}}
    await put(client, body(1, sources=[harbor(), edited]))
    assert await (await client.get("/api/snapshot?source_id=delivery")).read() != first


# ---- card replay ---------------------------------------------------------------

from datetime import timedelta  # noqa: E402

STATUS = "sensor.delivery_status"
ON_RULE = {"type": "ha_state", "entity_id": STATUS, "match": {"equals": "on"}, "hold_after_min": 0, "max_min": None}
START, END = T - timedelta(minutes=90), T - timedelta(minutes=60)


def rec(at, state, **attrs):
    return HistoryRecord(at, state, attrs)


async def replay_setup(client, env, history=None, rules=True):
    env.ha.history_records = history if history is not None else {
        STATUS: (rec(T - timedelta(hours=2), "off"), rec(START, "on"), rec(END, "off")),
        "sensor.pin": (rec(T - timedelta(hours=2), "4471"),)}
    rule_list = [rule(None, name="Food", source_id="delivery", trigger=ON_RULE)] if rules else []
    resp = await put(client, body(0, sources=[harbor(), CARD_SOURCE], rules=rule_list))
    assert resp.status == 200, await resp.text()


async def test_moments_list_each_activation_with_its_rule_newest_first(client, env):
    await replay_setup(client, env)
    resp = await client.get("/api/cards/delivery/moments")
    assert resp.status == 200
    assert await resp.json() == {
        "moments": [{"rule_id": "food", "rule_name": "Food", "start": START.isoformat(), "end": END.isoformat()}],
        "retention_start": (T - timedelta(hours=2)).isoformat()}


async def test_an_activation_still_in_progress_has_a_null_end(client, env):
    await replay_setup(client, env, {STATUS: (rec(START, "on"),)})
    moments = (await (await client.get("/api/cards/delivery/moments")).json())["moments"]
    assert moments[0]["end"] is None


async def test_a_card_with_no_ha_rule_has_no_moments(client, env):
    await replay_setup(client, env, rules=False)
    resp = await client.get("/api/cards/delivery/moments")
    assert await resp.json() == {"moments": [], "retention_start": None}


async def test_replay_routes_tell_unknown_ids_from_streams(client, env):
    await replay_setup(client, env)
    for path in ("moments", "changes?start=2026-06-21T20:00:00Z&end=2026-06-21T21:00:00Z"):
        assert (await client.get(f"/api/cards/nope/{path}")).status == 404
        resp = await client.get(f"/api/cards/camera/{path}")
        assert resp.status == 400 and (await resp.json())["error"] == "not_a_card"


async def test_a_replay_snapshot_is_a_jpeg_at_the_output_size_and_never_cached(client, env):
    import io

    from PIL import Image

    await replay_setup(client, env)
    resp = await client.get("/api/snapshot", params={"source_id": "delivery", "at": START.isoformat()})
    assert resp.status == 200 and resp.content_type == "image/jpeg"
    assert resp.headers["Cache-Control"] == "no-store"
    assert Image.open(io.BytesIO(await resp.read())).size == (1088, 1088)


@pytest.mark.parametrize("at,error", [
    ("2026-06-21T23:45:00+00:00", "at_future"),
    ("2999-01-01T00:00:00Z", "at_future"),
    ("2026-05-01T00:00:00Z", "at_too_old"),
    ("2026-06-21T20:00:00", "at_invalid"),
    ("soon", "at_invalid"),
    ("", "at_invalid"),
    ("9" * 5000, "at_invalid"),
])
async def test_a_replay_snapshot_with_a_bad_at_is_400(client, env, at, error):
    await replay_setup(client, env)
    resp = await client.get("/api/snapshot", params={"source_id": "delivery", "at": at})
    assert resp.status == 400 and (await resp.json())["error"] == error


async def test_a_replay_snapshot_of_a_stream_source_is_400(client, env):
    await replay_setup(client, env)
    resp = await client.get("/api/snapshot", params={"source_id": "camera", "at": START.isoformat()})
    assert resp.status == 400 and (await resp.json())["error"] == "replay_card_only"
    assert env.grabber.calls == []


async def test_a_replay_snapshot_of_an_unknown_source_is_404(client, env):
    resp = await client.get("/api/snapshot", params={"source_id": "nope", "at": START.isoformat()})
    assert resp.status == 404


async def test_the_live_snapshot_ignores_replay_and_still_works(client, env):
    await replay_setup(client, env)
    resp = await client.get("/api/snapshot?source_id=delivery")
    assert resp.status == 200 and env.ha.history_records  # served without asking history


async def test_every_replay_route_is_503_with_a_message_when_ha_is_disconnected(client, env):
    await replay_setup(client, env)
    env.ha.connected = False
    for url in ("/api/cards/delivery/moments",
                "/api/cards/delivery/changes?start=2026-06-21T20:00:00Z&end=2026-06-21T21:00:00Z",
                f"/api/snapshot?source_id=delivery&at={START.isoformat().replace('+', '%2B')}"):
        resp = await client.get(url)
        assert resp.status == 503, url
        assert await resp.json() == {"error": "ha_unavailable",
                                     "message": "Home Assistant isn't connected, so its history can't be read."}


async def test_replay_routes_are_503_busy_when_too_many_history_queries_are_in_flight(client, env):
    from director.card.history import HistoryBusy

    await replay_setup(client, env)

    async def busy(*args, **kwargs):
        raise HistoryBusy("full")

    env.ha.history = busy
    for url in ("/api/cards/delivery/moments",
                "/api/cards/delivery/changes?start=2026-06-21T20:00:00Z&end=2026-06-21T21:00:00Z",
                "/api/snapshot?source_id=delivery&at=2026-06-21T20:00:00Z"):
        resp = await client.get(url)
        assert resp.status == 503 and await resp.json() == {"error": "busy"}, url


async def test_instants_are_ceiled_to_the_millisecond_so_a_browser_instant_never_precedes_its_change(client, env):
    micro = START.replace(microsecond=123)
    await replay_setup(client, env, {STATUS: (rec(micro, "on"), rec(END.replace(microsecond=999_999), "off")),
                                     "sensor.pin": (rec(micro, "1"),)})
    moments = (await (await client.get("/api/cards/delivery/moments")).json())["moments"]
    assert moments[0]["start"] == (micro.replace(microsecond=1000)).isoformat()
    assert moments[0]["end"] == (END + timedelta(seconds=1)).isoformat()
    resp = await client.get("/api/cards/delivery/changes", params={
        "start": (START - timedelta(minutes=1)).isoformat(), "end": (START + timedelta(minutes=1)).isoformat()})
    assert await resp.json() == [micro.replace(microsecond=1000).isoformat()]


async def test_changes_list_instants_in_the_range_sorted(client, env):
    await replay_setup(client, env, {"sensor.pin": (rec(T - timedelta(minutes=50), "1"),
                                                    rec(T - timedelta(minutes=70), "0"),
                                                    rec(T - timedelta(minutes=20), "2"))})
    start, end = (T - timedelta(minutes=60)).isoformat(), T.isoformat()
    resp = await client.get("/api/cards/delivery/changes", params={"start": start, "end": end})
    assert resp.status == 200
    assert await resp.json() == [(T - timedelta(minutes=50)).isoformat(), (T - timedelta(minutes=20)).isoformat()]


@pytest.mark.parametrize("start,end,error", [
    ("2026-06-20T00:00:00Z", "2026-06-21T12:00:00Z", "range_too_long"),
    ("2026-06-21T12:00:00Z", "2026-06-21T11:00:00Z", "range_reversed"),
    ("2026-06-21T12:00:00Z", "later", "at_invalid"),
    ("2026-05-01T00:00:00Z", "2026-05-01T01:00:00Z", "at_too_old"),
    (None, "2026-06-21T12:00:00Z", "range_required"),
])
async def test_changes_validates_its_range(client, env, start, end, error):
    await replay_setup(client, env)
    params = {k: v for k, v in (("start", start), ("end", end)) if v is not None}
    resp = await client.get("/api/cards/delivery/changes", params=params)
    assert resp.status == 400 and (await resp.json())["error"] == error


# ---- map tiles --------------------------------------------------------------------

KEYED_TILES = {"url_template": "https://tiles.example/{z}/{x}/{y}.png?key={key}", "attribution": "© Example"}


async def map_tiles_after(client, version, tiles) -> dict:
    resp = await put(client, body(version, map_tiles=tiles))
    assert resp.status == 200, await resp.text()
    return (await resp.json())["settings"]["map_tiles"]


async def test_map_tiles_round_trip_and_the_key_is_write_only(client, env):
    saved = await map_tiles_after(client, 0, {**KEYED_TILES, "api_key": "SENTINEL-KEY"})
    assert saved == {**KEYED_TILES, "api_key_set": True}
    got = await (await client.get("/api/settings")).text()
    assert "SENTINEL-KEY" not in got and json.loads(got)["settings"]["map_tiles"]["api_key_set"] is True
    kept = await map_tiles_after(client, 1, {**KEYED_TILES, "attribution": "© Other"})  # no api_key: kept
    assert kept["api_key_set"] is True and env.store.current().map_tiles.api_key == "SENTINEL-KEY"
    cleared = await map_tiles_after(client, 2, {**KEYED_TILES, "api_key": ""})
    assert cleared["api_key_set"] is False and env.store.current().map_tiles.api_key is None


async def test_an_invalid_tile_template_is_422_naming_the_field(client, env):
    resp = await put(client, body(0, map_tiles={**KEYED_TILES, "url_template": "https://t.example/tile.png"}))
    assert resp.status == 422
    assert "map_tiles.url_template" in (await resp.json())["fields"]
    assert env.store.version == 0


async def test_info_says_when_the_yaml_env_var_supplies_the_key_without_revealing_it(aiohttp_client, tmp_path):
    from director.config import MapTilesConfig

    env = Env(tmp_path)
    env.cfg = CFG.model_copy(update={"map_tiles": MapTilesConfig(key_env="TILE_KEY")})
    env.environ["TILE_KEY"] = "SENTINEL-ENV-KEY"
    client = await aiohttp_client(env.app())
    text = await (await client.get("/api/settings")).text()
    assert json.loads(text)["info"]["map_key_from_env"] is True
    assert "SENTINEL-ENV-KEY" not in text and "TILE_KEY" not in text


async def test_snapshot_serves_the_sources_jpeg_with_size_headers_and_no_store(client, env):
    resp = await client.get("/api/snapshot?source_id=camera")
    assert resp.status == 200 and resp.content_type == "image/jpeg"
    assert resp.headers["X-Source-Width"] == "2560" and resp.headers["X-Source-Height"] == "1440"
    assert resp.headers["Cache-Control"] == "no-store"
    assert await resp.read() == JPEG
    assert env.grabber.calls == [CFG.source_url]


async def test_snapshot_needs_a_known_source_id(client, env):
    resp = await client.get("/api/snapshot")
    assert resp.status == 400 and (await resp.json())["error"] == "source_id_required"
    resp = await client.get("/api/snapshot?source_id=nope")
    assert resp.status == 404 and (await resp.json())["error"] == "unknown_source"
    assert env.grabber.calls == []


async def test_snapshot_timeout_is_504_and_failure_is_502(client, env):
    env.grabber.error = GrabTimeout("slow")
    resp = await client.get("/api/snapshot?source_id=camera")
    assert resp.status == 504 and "error" in await resp.json()
    env.grabber.error = GrabFailed("ffmpeg exited 1 for https://secret@cam")
    resp = await client.get("/api/snapshot?source_id=camera")
    assert resp.status == 502
    assert "secret" not in await resp.text()


# ---- play now ------------------------------------------------------------------

async def test_play_now_without_a_body_plays_the_default(client, env):
    resp = await client.post("/play-now")
    assert resp.status == 200 and (await resp.json())["ok"] is True
    assert env.control.calls == ["play_now"] and env.control.sources == [None]


async def test_play_now_with_a_source_id(client, env):
    resp = await client.post("/play-now", data=json.dumps({"source_id": "sky"}),
                             headers={"Content-Type": "application/json"})
    assert resp.status == 200 and env.control.sources == ["sky"]


@pytest.mark.parametrize(("error", "status", "code"), [("unknown", 404, "unknown_source"), ("none", 409, "no_source")])
async def test_play_now_errors(client, env, error, status, code):
    env.control.play_error = error
    resp = await client.post("/play-now", data=json.dumps({"source_id": "x"}),
                             headers={"Content-Type": "application/json"})
    assert resp.status == status and (await resp.json())["error"] == code


@pytest.mark.parametrize("minutes", [1, 720])
async def test_play_now_accepts_a_duration_in_range(client, env, minutes):
    resp = await client.post("/play-now", data=json.dumps({"source_id": "sky", "duration_min": minutes}),
                             headers={"Content-Type": "application/json"})
    assert resp.status == 200 and env.control.durations == [minutes]


@pytest.mark.parametrize("body", [{"source_id": "sky"}, {"duration_min": None}])
async def test_play_now_without_a_duration_leaves_the_default(client, env, body):
    resp = await client.post("/play-now", data=json.dumps(body), headers={"Content-Type": "application/json"})
    assert resp.status == 200 and env.control.durations == [None]


@pytest.mark.parametrize("raw", ["{nope", "[]", '{"source_id": 5}', '{"source_id": "x", "extra": 1}',
                                 '{"duration_min": 0}', '{"duration_min": 721}', '{"duration_min": 1.5}',
                                 '{"duration_min": true}', '{"duration_min": "30"}'])
async def test_play_now_rejects_a_bad_body(client, env, raw):
    resp = await client.post("/play-now", data=raw, headers={"Content-Type": "application/json"})
    assert resp.status == 400 and env.control.calls == []


async def test_play_now_body_needs_json(client, env):
    resp = await client.post("/play-now", data="source_id=x", headers={"Content-Type": "text/plain"})
    assert resp.status == 415 and env.control.calls == []


# ---- HA entity picker ------------------------------------------------------------

async def test_entities_search_with_q_and_the_cap(client, env):
    data = await (await client.get("/api/ha/entities?q=s0")).json()
    assert data == [{"entity_id": f"sensor.s0{i}", "name": f"Sensor {i}", "state": "1", "attributes": []}
                    for i in range(10)]
    assert len(await (await client.get("/api/ha/entities")).json()) == 50
    assert env.ha.queries[-1] == ("", 50)


async def test_entities_unavailable_is_503(client, env):
    env.ha.catalog = None
    env.ha.status = "unconfigured"
    resp = await client.get("/api/ha/entities?q=x")
    assert resp.status == 503
    assert await resp.json() == {"error": "ha_unavailable", "ha": "unconfigured"}


async def test_entities_can_be_filtered_by_domain_on_the_server(client, env):
    env.ha.catalog = [*env.ha.catalog, Entity("image.courier", "Courier photo", "t1", ("access_token",))]
    data = await (await client.get("/api/ha/entities?q=&domain=image")).json()
    assert data == [{"entity_id": "image.courier", "name": "Courier photo", "state": "t1",
                     "attributes": ["access_token"]}]
    assert env.ha.queries[-1] == ("", 50, "image")


async def test_an_event_entitys_types_are_listed_and_other_entities_have_no_key(client, env):
    env.ha.catalog = [Entity("event.bell", "Bell", "t1", ("event_type",), ("ring", "motion")),
                      Entity("sensor.s", "S", "1")]
    data = await (await client.get("/api/ha/entities?q=")).json()
    assert data == [{"entity_id": "event.bell", "name": "Bell", "state": "t1", "attributes": ["event_type"],
                     "event_types": ["ring", "motion"]},
                    {"entity_id": "sensor.s", "name": "S", "state": "1", "attributes": []}]


async def test_an_entitys_options_are_listed_when_it_has_them(client, env):
    env.ha.catalog = [Entity("sensor.order", "Order", "a", (), None, ("a", "b")), Entity("sensor.s", "S", "1")]
    data = await (await client.get("/api/ha/entities?q=")).json()
    assert data == [{"entity_id": "sensor.order", "name": "Order", "state": "a", "attributes": [],
                     "options": ["a", "b"]},
                    {"entity_id": "sensor.s", "name": "S", "state": "1", "attributes": []}]


@pytest.mark.parametrize("domain", ["Image", "image.x", "../x", "", "a" * 65])
async def test_a_bad_domain_is_400(client, env, domain):
    resp = await client.get("/api/ha/entities", params={"q": "x", "domain": domain})
    assert resp.status == 400 and (await resp.json())["error"] == "bad_domain"
    assert env.ha.queries == []


async def test_entities_query_is_capped_in_length(client, env):
    resp = await client.get("/api/ha/entities?q=" + "a" * 101)
    assert resp.status == 400


# ---- status ------------------------------------------------------------------

async def test_api_status_adds_v2_fields_and_v1_status_is_unchanged(client, env):
    v1 = await (await client.get("/status")).json()
    assert list(v1) == list(STATUS_FIELDS)
    v2 = await (await client.get("/api/status")).json()
    assert {k: v2[k] for k in STATUS_FIELDS} == v1
    assert v2["enabled"] is True and v2["version"] == "1.2.3" and v2["settings_version"] == 0
    iso = T.isoformat()
    assert v2["current"] == {**CURRENT, "start": iso}
    assert v2["next"] == {"rule_id": "noise", "rule_name": "Noise", "at": None}
    assert v2["ha"] == "connected" and v2["skip_until"] == iso
    assert v2["weather"] == {"alerts": "ok", "rain": "waiting"}
    assert v2["calendar_errors"] == {"calendar.family": "not found"}
    assert (v2["sunset_today"], v2["sunset_tomorrow"], v2["retry_at"], v2["session_started_at"],
            v2["error_at"]) == (iso, iso, iso, iso, iso)
    assert v2["last_show"] == {"ended_at": iso, "reason": "window_closed", "rule_id": "golden-hour",
                               "source_id": "camera"}
    assert v2["backoff_cause"] == "skipped"
    assert v2["paused"] == {"skip_until": iso, "suppressed": [{"rule_id": "noise", "rule_name": "Noise",
                                                               "until": iso}]}
    assert "credentials" not in v2 and "internal_debug" not in v2
    await put(client, body(0, enabled=False))
    assert (await (await client.get("/api/status")).json())["settings_version"] == 1


# ---- static files ------------------------------------------------------------

@pytest.fixture
def web_root(tmp_path):
    root = tmp_path / "web"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<!doctype html><title>HomeView</title>")
    (root / "assets" / "app-abc123.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("outside the web root")
    return root


async def test_static_index_and_assets_are_served(aiohttp_client, tmp_path, web_root):
    client = await aiohttp_client(Env(tmp_path, web_root).app())
    resp = await client.get("/")
    assert resp.status == 200 and "HomeView" in await resp.text()
    assert resp.headers["Cache-Control"] == "no-cache"
    asset = await client.get("/assets/app-abc123.js")
    assert asset.status == 200 and "immutable" in asset.headers["Cache-Control"]


@pytest.mark.parametrize("path", ["/../secret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt",
                                  "/assets/%2e%2e/%2e%2e/secret.txt", "/%2Fetc/passwd"])
async def test_static_never_escapes_the_web_root(aiohttp_client, tmp_path, web_root, path):
    client = await aiohttp_client(Env(tmp_path, web_root).app())
    resp = await client.get(path)
    assert resp.status == 404 and "outside" not in await resp.text()


async def test_unknown_paths_and_a_missing_web_root_are_json_404_and_the_api_still_works(
        aiohttp_client, tmp_path):
    client = await aiohttp_client(Env(tmp_path, tmp_path / "does-not-exist").app())
    for path in ("/", "/nope", "/api/nope"):
        resp = await client.get(path)
        assert resp.status == 404 and resp.content_type == "application/json"
    assert (await client.get("/api/settings")).status == 200
    assert (await client.get("/healthz")).status == 200


async def test_no_web_root_configured_is_also_a_json_404(aiohttp_client, tmp_path):
    client = await aiohttp_client(Env(tmp_path, None).app())
    assert (await client.get("/")).status == 404
    assert (await client.get("/api/status")).status == 200


@pytest.mark.parametrize("tail", ["../secret.txt", "assets/../../secret.txt", "/etc/passwd", "//etc/passwd",
                                  "assets/../../../etc/passwd", "link-out/secret.txt"])
def test_static_resolver_rejects_escapes_including_symlinks(tmp_path, web_root, tail):
    from director.static import _resolve

    (web_root / "link-out").symlink_to(tmp_path, target_is_directory=True)
    assert _resolve(web_root.resolve(), tail) is None
    assert _resolve(web_root.resolve(), "") == (web_root / "index.html").resolve()


# ---- Host allowlist (DNS rebinding) ---------------------------------------------

ALLOWED = ["homeview.local", "192.168.1.10:8780", "localhost:8780"]


class GuardedEnv(Env):
    def app(self):
        app = build_api_app(self.control, allowed_hosts=ALLOWED)
        install_v2(app, self.control, ApiV2(CFG, self.store, self.cache, self.web_root, "1.2.3"))
        return app


@pytest.fixture
async def guarded(aiohttp_client, tmp_path):
    env = GuardedEnv(tmp_path)
    return await aiohttp_client(env.app()), env


JSON_HEADERS = {"Content-Type": "application/json"}


@pytest.mark.parametrize("path", ["/api/settings", "/api/snapshot", "/api/status"])
async def test_rebound_host_cannot_read_the_api(guarded, path):
    client, env = guarded
    resp = await client.get(path, headers={"Host": "attacker.example:8780"})
    assert resp.status == 403 and (await resp.json())["error"] == "forbidden_host"
    assert env.grabber.calls == []


async def test_rebound_host_cannot_write_even_without_an_origin(guarded):
    client, env = guarded
    host = {"Host": "attacker.example:8780"}
    assert (await client.put("/api/settings", data=json.dumps(body(0)),
                             headers={**host, **JSON_HEADERS})).status == 403
    assert (await client.post("/play-now", headers=host)).status == 403
    assert env.control.calls == [] and env.store.version == 0


@pytest.mark.parametrize("host", ["homeview.local", "192.168.1.10:8780", "localhost:8780",
                                  "HomeView.Local"])
async def test_allowed_hosts_pass_with_no_origin(guarded, host):
    client, env = guarded
    assert (await client.get("/api/settings", headers={"Host": host})).status == 200
    assert (await client.post("/stop", headers={"Host": host})).status == 200
    assert (await put(client, body(0, enabled=False), headers={"Host": host, **JSON_HEADERS})).status == 200


async def test_origin_must_also_be_allowed_and_match_the_host(guarded):
    client, _ = guarded
    host = {"Host": "homeview.local"}
    ok = {**host, "Origin": "https://homeview.local"}
    assert (await client.post("/stop", headers=ok)).status == 200
    assert (await client.get("/api/settings", headers=ok)).status == 200
    rebound = {**host, "Origin": "https://attacker.example"}
    assert (await client.post("/stop", headers=rebound)).status == 403
    assert (await client.get("/api/settings", headers=rebound)).status == 403
    other_allowed = {**host, "Origin": "http://localhost:8780"}  # allowed, but not the host it asked for
    assert (await client.post("/stop", headers=other_allowed)).status == 403


async def test_v1_status_and_healthz_reads_are_not_host_guarded(guarded):
    client, _ = guarded
    host = {"Host": "attacker.example"}
    assert (await client.get("/status", headers=host)).status == 200
    assert (await client.get("/healthz", headers=host)).status == 200


async def test_static_files_are_not_host_guarded(aiohttp_client, tmp_path, web_root):
    env = GuardedEnv(tmp_path, web_root)
    client = await aiohttp_client(env.app())
    assert (await client.get("/", headers={"Host": "attacker.example"})).status == 200


# ---- Now Playing sources ----------------------------------------------------------------------

NP_SOURCE = {"id": None, "name": "TV now", "kind": "now_playing", "now_playing": {"device_id": "living-room"}}


async def test_a_now_playing_snapshot_is_a_jpeg_of_its_card(client, env):
    import io

    from PIL import Image

    assert (await put(client, body(0, sources=[harbor(), NP_SOURCE]))).status == 200
    resp = await client.get("/api/snapshot?source_id=tv-now")
    assert resp.status == 200 and resp.content_type == "image/jpeg"
    assert Image.open(io.BytesIO(await resp.read())).size == (1088, 1088)
    assert env.grabber.calls == []
    replay = await client.get("/api/snapshot?source_id=tv-now&at=2026-12-06T00:00:00Z")
    assert replay.status == 400


async def test_a_now_playing_source_on_an_unknown_apple_tv_is_422_at_its_path(client, env):
    resp = await put(client, body(0, sources=[harbor(), {**NP_SOURCE, "now_playing": {"device_id": "den"}}]))
    assert resp.status == 422
    assert set((await resp.json())["fields"]) == {"sources.1.now_playing.device_id"}


async def test_a_storefront_save_round_trips_and_a_bad_one_is_a_field_error(client, env):
    resp = await put(client, body(0, icon_storefront="gb"))
    assert resp.status == 200 and (await resp.json())["settings"]["icon_storefront"] == "gb"
    resp = await put(client, body(1, icon_storefront="GB"))
    assert resp.status == 422 and "icon_storefront" in (await resp.json())["fields"]
    assert env.saves == 1


# ---- camera streams with an overlay ------------------------------------------------------------

OVERLAY_CARD = {"title": "Print", "fields": PRINT_FIELDS, "highlight_field": None, "image_entity": None, "map": None,
                "layout": "progress", "progress": {"end": 0, "start": None, "percent": None, "details": []}}


def camera_stream(**changes) -> dict:
    return {"id": None, "name": "Printer", "kind": "stream", "camera_entity": "camera.printer", "crop": None,
            "overlay": {"card": OVERLAY_CARD}, **changes}


async def test_a_camera_stream_with_an_overlay_round_trips_without_a_stream_grab(client, env):
    resp = await put(client, body(0, sources=[harbor(), camera_stream()]))
    assert resp.status == 200, await resp.text()
    saved = (await (await client.get("/api/settings")).json())["settings"]["sources"]
    assert saved[1] == {**camera_stream(), "id": "printer"}
    assert saved[0] == {"id": "camera", "name": "Camera", "kind": "stream", "url": CFG.source_url,
                        "crop": {"x": 200, "y": 0, "size": 1440}}  # a URL stream keeps its exact shape
    assert env.grabber.calls == []


async def test_a_camera_streams_crop_is_checked_against_the_cameras_picture(client, env):
    resp = await put(client, body(0, sources=[harbor(), camera_stream(crop={"x": 700, "y": 0, "size": 600})]))
    assert resp.status == 422
    assert "1280x720" in (await resp.json())["fields"]["sources.1.crop"]
    assert env.pictures.requests == ["camera.printer"] and env.grabber.calls == []
    ok = await put(client, body(0, sources=[harbor(), camera_stream(crop={"x": 40, "y": 0, "size": 720})]))
    assert ok.status == 200, await ok.text()


async def test_a_camera_streams_crop_reports_an_unavailable_picture(client, env):
    env.pictures.picture = None
    resp = await put(client, body(0, sources=[harbor(), camera_stream(crop={"x": 0, "y": 0, "size": 600})]))
    assert resp.status == 422
    assert "picture" in (await resp.json())["fields"]["sources.1.crop"]


async def test_a_camera_streams_snapshot_is_the_cameras_still(client, env):
    import io

    assert (await put(client, body(0, sources=[harbor(), camera_stream()]))).status == 200
    resp = await client.get("/api/snapshot?source_id=printer")
    assert resp.status == 200 and resp.content_type == "image/jpeg"
    assert (resp.headers["X-Source-Width"], resp.headers["X-Source-Height"]) == ("1280", "720")
    assert Image.open(io.BytesIO(await resp.read())).size == (1280, 720)
    assert env.grabber.calls == [] and env.pictures.requests[-1] == "camera.printer"
    env.pictures.picture = None
    assert (await client.get("/api/snapshot?source_id=printer")).status == 502


# ---- weather -----------------------------------------------------------------------

WEATHER_KEY = "SENTINEL-weather-key-1234"


async def weather_after(client, version, weather) -> dict:
    resp = await put(client, body(version, weather=weather))
    assert resp.status == 200, await resp.text()
    return (await resp.json())["settings"]["weather"]


async def test_the_pirate_weather_key_is_write_only_over_the_api(client, env):
    saved = await weather_after(client, 0, {"provider": "auto", "pirate_weather_key": WEATHER_KEY})
    assert saved == {"provider": "auto", "key_set": True, "key_hint": WEATHER_KEY[-4:]}
    got = await (await client.get("/api/settings")).text()
    assert WEATHER_KEY not in got and json.loads(got)["settings"]["weather"]["key_set"] is True
    kept = await weather_after(client, 1, {"provider": "open-meteo"})
    assert kept["key_set"] is True and env.store.current().weather.pirate_weather_key == WEATHER_KEY
    cleared = await weather_after(client, 2, {"provider": "open-meteo", "pirate_weather_key": ""})
    assert cleared["key_set"] is False and env.store.current().weather.pirate_weather_key is None


async def test_a_malformed_weather_key_is_422_without_echoing_it(client, env):
    resp = await put(client, body(0, weather={"provider": "auto", "pirate_weather_key": "bad key " + WEATHER_KEY}))
    text = await resp.text()
    assert resp.status == 422 and "weather.pirate_weather_key" in text and WEATHER_KEY not in text


class KeyCheck:
    """A fake `ApiV2.weather_check`: answers `outcome` and records what it was asked."""

    def __init__(self, outcome="ok") -> None:
        self.outcome, self.calls = outcome, []

    async def __call__(self, key, lat, lon):
        self.calls.append((key, lat, lon))
        return self.outcome


@pytest.fixture
def key_check(env):
    env.weather_check = KeyCheck()
    return env.weather_check


async def test_a_new_pirate_key_is_checked_once_against_the_homes_point_and_reported(key_check, client, env):
    resp = await put(client, body(0, weather={"provider": "auto", "pirate_weather_key": WEATHER_KEY}))
    data = await resp.json()
    assert resp.status == 200 and data["weather_key_check"] == "ok"
    assert key_check.calls == [(WEATHER_KEY, CFG.location.lat, CFG.location.lon)]
    assert "weather_key_check" not in await (await client.get("/api/settings")).json()


async def test_a_rejected_key_is_422_naming_the_field_and_nothing_is_saved_or_leaked(key_check, client, env, caplog):
    key_check.outcome = "rejected"
    with caplog.at_level(logging.DEBUG):
        resp = await put(client, body(0, weather={"provider": "auto", "pirate_weather_key": WEATHER_KEY}))
    text = await resp.text()
    assert resp.status == 422 and (await resp.json())["fields"] == {
        "weather.pirate_weather_key": "Pirate Weather rejected this key"}
    assert WEATHER_KEY not in text and WEATHER_KEY not in caplog.text
    assert env.store.version == 0 and env.store.current().weather.pirate_weather_key is None


async def test_an_unreachable_service_saves_the_key_unverified(key_check, client, env):
    key_check.outcome = "unreachable"
    resp = await put(client, body(0, weather={"provider": "auto", "pirate_weather_key": WEATHER_KEY}))
    assert resp.status == 200 and (await resp.json())["weather_key_check"] == "unverified"
    assert env.store.current().weather.pirate_weather_key == WEATHER_KEY


async def test_an_unchanged_key_or_a_removal_makes_no_call(key_check, client, env):
    await put(client, body(0, weather={"provider": "auto", "pirate_weather_key": WEATHER_KEY}))
    key_check.calls.clear()
    again = await put(client, body(1, weather={"provider": "open-meteo", "pirate_weather_key": WEATHER_KEY}))
    removed = await put(client, body(2, weather={"provider": "open-meteo", "pirate_weather_key": ""}))
    assert again.status == 200 and removed.status == 200 and key_check.calls == []
    assert "weather_key_check" not in await again.json() and "weather_key_check" not in await removed.json()


async def test_a_save_that_fails_anyway_makes_no_key_call(key_check, client, env):
    resp = await put(client, body(0, retry_count=99, weather={"provider": "auto", "pirate_weather_key": WEATHER_KEY}))
    assert resp.status == 422 and key_check.calls == []


# ---- built-in sports teams ---------------------------------------------------

def team_activity(entity: str, template: dict | None = None) -> dict:
    return {"id": None, "name": "Game", "enabled": True, "entity": entity,
            "template": template or {"type": "score", "note_attribute": None}, "active_when": None}


@pytest.mark.parametrize("entity", ["sports.nba_0", "sports.nba_abc", "sports.soccer_18"])
async def test_a_bad_built_in_team_gets_422_naming_the_activity_and_changes_nothing(client, env, entity):
    resp = await put(client, body(0, activities=[team_activity(entity)]))
    assert resp.status == 422
    data = await resp.json()
    assert "sports.<nba|nfl|mlb|nhl|wnba>_<ESPN team id>" in data["fields"]["activities.0"]
    assert env.store.version == 0


async def test_a_built_in_team_on_another_template_gets_422(client):
    resp = await put(client, body(0, activities=[team_activity("sports.nba_18", {"type": "rain", "attribute": "forecast"})]))
    assert resp.status == 422
    assert "built-in scores need the score template" in (await resp.json())["fields"]["activities.0"]


async def test_a_valid_built_in_team_saves_and_is_never_subscribed_from_home_assistant(client, env):
    resp = await put(client, body(0, activities=[team_activity("sports.nba_18")]))
    assert resp.status == 200
    assert all("sports.nba_18" not in entities for entities in env.ha.entity_sets)


async def test_a_bottom_header_position_round_trips_on_a_stream_source_and_top_is_omitted(client, env):
    resp = await put(client, body(0, sources=[{**harbor(), "header_position": "bottom"}]))
    assert resp.status == 200
    assert (await resp.json())["settings"]["sources"][0]["header_position"] == "bottom"
    resp = await put(client, body(1, sources=[{**harbor(), "header_position": "top"}]))
    assert resp.status == 200
    assert "header_position" not in (await resp.json())["settings"]["sources"][0]


async def test_a_bottom_header_position_on_a_card_source_is_422_at_its_field(client, env):
    card = {**CARD_SOURCE, "header_position": "bottom"}
    resp = await put(client, body(0, sources=[harbor(), card]))
    assert resp.status == 422
    assert "sources.1.header_position" in (await resp.json())["fields"]


# ---- stream URL credentials --------------------------------------------------

SECRET_URL = "rtsp://admin:hunter2@cam.lan:554/live?channel=1&token=s3cr3t"
MASKED_URL = "rtsp://***@cam.lan:554/live?channel=1&token=***"


async def save_secret_source(client) -> dict:
    res = await put(client, body(sources=[source("camera", url=SECRET_URL)]))
    assert res.status == 200, await res.text()
    return await res.json()


def stored_url(env) -> str:
    return env.store.current().sources[0].url


async def test_stream_credentials_never_reach_a_client(client, env):
    saved = await save_secret_source(client)
    fetched = await (await client.get("/api/settings")).json()
    stale = await (await put(client, {"settings_version": 0, "settings": fetched["settings"]})).json()
    for data in (saved, fetched, stale["current"]):
        assert data["settings"]["sources"][0]["url"] == MASKED_URL
        assert "hunter2" not in json.dumps(data) and "s3cr3t" not in json.dumps(data)
    assert stored_url(env) == SECRET_URL and "hunter2" in env.path.read_text()


async def test_saving_the_masked_url_back_keeps_the_stored_one(client, env):
    data = await save_secret_source(client)
    res = await put(client, {"settings_version": 1, "settings": data["settings"]})
    assert res.status == 200 and stored_url(env) == SECRET_URL


async def test_a_cropped_masked_url_saved_back_is_not_probed_again(client, env):
    crop = {"x": 200, "y": 0, "size": 1440}
    data = await (await put(client, body(sources=[source("camera", url=SECRET_URL, crop=crop)]))).json()
    res = await put(client, {"settings_version": 1, "settings": data["settings"]})
    assert res.status == 200 and env.grabber.calls == [SECRET_URL]


async def test_a_new_url_replaces_the_stored_one(client, env):
    await save_secret_source(client)
    new = "rtsp://admin:n3w@cam.lan:554/live"
    res = await put(client, body(1, sources=[source("camera", url=new)]))
    assert res.status == 200 and stored_url(env) == new


@pytest.mark.parametrize("edited", [
    "rtsp://***@evil.lan:554/live?channel=1&token=***",  # another host must never inherit the password
    "rtsp://***@cam.lan:554/live?channel=2&token=***",
    "rtsp://cam.lan:554/live?token=***",
], ids=["host", "query", "token-only"])
async def test_an_edited_url_cannot_reuse_the_hidden_secrets(client, env, edited):
    await save_secret_source(client)
    res = await put(client, body(1, sources=[source("camera", url=edited)]))
    assert res.status == 422 and "sources.0.url" in (await res.json())["fields"]
    assert stored_url(env) == SECRET_URL


async def test_a_masked_url_cannot_be_copied_to_a_new_source(client, env):
    data = await save_secret_source(client)
    copies = [data["settings"]["sources"][0], source(None, "Copy", url=MASKED_URL)]
    res = await put(client, body(1, sources=copies))
    assert res.status == 422 and "sources.1.url" in (await res.json())["fields"]


@pytest.mark.parametrize("edited", [
    "rtsp://root:***@cam.lan:554/live",
    "rtsp://***:hunter3@cam.lan:554/live",
    "rtsp://admin:%2A%2A%2A@cam.lan:554/live",
    "rtsp://%2a%2a%2a@cam.lan:554/live",
    "rtsp://cam.lan:554/live?token=%2A%2A%2A",
    "rtsp://cam.lan:554/live?token=abc***",
    "rtsp://cam.lan:554/live?channel=***",
], ids=["new-user", "new-password", "encoded-password", "encoded-userinfo", "encoded-token", "partial-token",
        "plain-param"])
async def test_a_leftover_placeholder_is_never_saved(client, env, edited):
    await save_secret_source(client)
    res = await put(client, body(1, sources=[source("camera", url=edited)]))
    assert res.status == 422 and "sources.0.url" in (await res.json())["fields"]
    assert stored_url(env) == SECRET_URL
