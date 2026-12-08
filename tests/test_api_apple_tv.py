"""The Apple TV API: shapes, the origin guard, the shared pairing gate, removal in use, apps and
artwork, and write-only credentials (the sentinel sweep)."""

from __future__ import annotations

import io
import json
import logging

import pytest
from PIL import Image

from director.api import build_api_app
from director.api_apple_tv import install_apple_tvs
from director.api_receiver import install_receiver
from director.apple_tv_pyatv import PyatvAppleTvs
from director.apple_tv_setup import AppleTvSetup
from director.apple_tv_store import AppleTvStore
from director.config import RetryConfig
from director.now_playing import NowPlayingService
from director.rules import NowPlaying, NowPlayingSource, Rule
from director.settings import EffectiveSettings
from tests.fakes import FakeAtvConfig, FakePlaying, FakePyatv, settle
from tests.test_receiver_setup import Rig as ReceiverRig

HOST = "127.0.0.1:8780"
HEADERS = {"Host": HOST}
JSON = {"Content-Type": "application/json"}
AIR, COMP = "SENTINEL-AIR-c0de", "SENTINEL-COMP-f00d"
LIVING = FakeAtvConfig("Living Room", "192.168.4.40", identifier="ATV-LIVING", model="AppleTV11,1")
DEN = FakeAtvConfig("Den", "192.168.4.44", identifier="ATV-DEN", companion=False)
TV_SOURCE = NowPlayingSource(id="tv-now", name="TV now", kind="now_playing",
                             now_playing=NowPlaying(device_id="living-room"))
TV_RULE = Rule.model_validate({"id": "tv", "name": "TV time", "enabled": True, "source_id": "tv-now",
                               "trigger": {"type": "now_playing", "device_id": "living-room"},
                               "active_hours": None})
MUTATING = [
    ("/api/apple-tvs/discover", {}),
    ("/api/apple-tvs/scan", {"ip": "192.168.4.40"}),
    ("/api/apple-tvs/pair/start", {"device": "ATV-LIVING", "protocol": "airplay"}),
    ("/api/apple-tvs/pair/finish", {"session_id": "x", "pin": "1234"}),
    ("/api/apple-tvs/pair/skip", {"session_id": "x"}),
    ("/api/apple-tvs/pair/cancel", {}),
    ("/api/apple-tvs/living-room/apps/refresh", {}),
]


class Rig:
    """Add Apple TV and the Now Playing service over fake pyatv, on the receiver wizard's gate."""

    def __init__(self, receiver: ReceiverRig, tmp_path) -> None:
        self.receiver = receiver
        self.clock = receiver.clock
        self.fake = FakePyatv([LIVING, DEN])
        self.store = AppleTvStore(tmp_path / "atv")
        boundary = PyatvAppleTvs(scan=self.fake.scan, pair=self.fake.pair, connect=self.fake.connect,
                                 environ={}, timeout=1)
        self.service = NowPlayingService(self.store, boundary, self.clock, lambda: None)
        self.setup = AppleTvSetup(receiver.gate, boundary, self.store, self.service)
        self.used = False

    def settings(self) -> EffectiveSettings:
        sources, rules = ((TV_SOURCE,), (TV_RULE,)) if self.used else ((), ())
        return EffectiveSettings(enabled=True, retry=RetryConfig(), sources=sources, rules=rules)

    async def close(self) -> None:
        await self.setup.close()
        await self.service.close()


@pytest.fixture
async def rig(tmp_path):
    async with ReceiverRig(tmp_path) as receiver:
        made = Rig(receiver, tmp_path)
        made.service.start()
        yield made
        await made.close()


async def client_for(aiohttp_client, rig: Rig):
    app = build_api_app(rig.receiver.runner, [HOST])
    install_receiver(app, rig.receiver.setup)
    install_apple_tvs(app, rig.setup, rig.service, rig.store, rig.settings)
    return await aiohttp_client(app, headers=HEADERS)


async def post(client, path, body=None, **kw):
    return await client.post(path, data=json.dumps(body or {}), headers={**JSON, **kw.pop("headers", {})}, **kw)


async def add_living_room(client, rig: Rig, companion: bool = True) -> str:
    """Find, Code 1, then Code 2 (or skip): the Living Room is in the library."""
    await post(client, "/api/apple-tvs/discover")
    rig.fake.finish_script.append(AIR)
    started = await post(client, "/api/apple-tvs/pair/start", {"device": "ATV-LIVING", "protocol": "airplay"})
    sid = (await started.json())["session_id"]
    first = await (await post(client, "/api/apple-tvs/pair/finish", {"session_id": sid, "pin": "1234"})).json()
    assert first == {"done": False, "next": "companion", "device_id": None}
    if not companion:
        return (await (await post(client, "/api/apple-tvs/pair/skip", {"session_id": sid})).json())["device_id"]
    rig.fake.finish_script.append(COMP)
    await post(client, "/api/apple-tvs/pair/start", {"device": "ATV-LIVING", "protocol": "companion",
                                                     "session_id": sid})
    done = await (await post(client, "/api/apple-tvs/pair/finish", {"session_id": sid, "pin": "1234"})).json()
    assert done == {"done": True, "next": None, "device_id": "living-room"}
    await settle()
    return done["device_id"]


async def test_the_list_is_empty_with_the_cap_before_anything_is_added(aiohttp_client, rig):
    client = await client_for(aiohttp_client, rig)
    assert await (await client.get("/api/apple-tvs")).json() == {"devices": [], "max": 5}


async def test_the_list_shows_status_what_is_playing_and_what_uses_it(aiohttp_client, rig):
    client = await client_for(aiohttp_client, rig)
    await add_living_room(client, rig)
    rig.fake.playing = FakePlaying(state="Playing", title="Woe’s Hollow", series="Severance", season=2, episode=4,
                                   position=100, total_time=2462, hash="art-1")
    rig.fake.app = ("com.apple.TVWatchList", "TV")
    await rig.clock.advance(15)
    rig.used = True
    body = await (await client.get("/api/apple-tvs")).json()
    assert body == {"max": 5, "devices": [{
        "id": "living-room", "name": "Living Room", "model": "AppleTV11,1", "address": "192.168.4.40",
        "paired": {"airplay": True, "companion": True}, "status": "connected", "retry_in_s": None,
        "now_playing": {"play_state": "playing", "app_id": "com.apple.TVWatchList", "app_name": "TV",
                        "title": "Woe’s Hollow", "series": "Severance", "season": 2, "episode": 4,
                        "artist": None, "has_artwork": False},
        "recent_apps": [{"bundle_id": "com.apple.TVWatchList", "name": "TV"}],
        "used_by": {"sources": ["TV now"], "rules": ["TV time"]},
    }]}


async def test_discover_and_scan_shapes(aiohttp_client, rig):
    client = await client_for(aiohttp_client, rig)
    found = await (await post(client, "/api/apple-tvs/discover")).json()
    assert found == {"apple_tvs": [
        {"id": "ATV-DEN", "name": "Den", "model": "Apple TV 4K (gen 2)", "ip": "192.168.4.44", "companion": False, "added": False},
        {"id": "ATV-LIVING", "name": "Living Room", "model": "AppleTV11,1", "ip": "192.168.4.40", "companion": True,
         "added": False}]}
    hit = await post(client, "/api/apple-tvs/scan", {"ip": "192.168.4.40"})
    assert hit.status == 200 and (await hit.json())["apple_tv"]["id"] == "ATV-LIVING"
    miss = await post(client, "/api/apple-tvs/scan", {"ip": "192.168.4.99"})
    assert miss.status == 404 and await miss.json() == {"error": "not_found"}
    bad = await post(client, "/api/apple-tvs/scan", {"ip": "8.8.8.8"})
    assert bad.status == 400 and await bad.json() == {"error": "bad_ip"}


async def test_errors_are_codes(aiohttp_client, rig):
    client = await client_for(aiohttp_client, rig)
    await post(client, "/api/apple-tvs/discover")
    unknown = await post(client, "/api/apple-tvs/pair/start", {"device": "ATV-NOPE", "protocol": "airplay"})
    assert unknown.status == 404 and await unknown.json() == {"error": "not_found"}
    protocol = await post(client, "/api/apple-tvs/pair/start", {"device": "ATV-LIVING", "protocol": "mrp"})
    assert protocol.status == 400 and await protocol.json() == {"error": "bad_protocol"}
    sid = (await (await post(client, "/api/apple-tvs/pair/start",
                             {"device": "ATV-LIVING", "protocol": "airplay"})).json())["session_id"]
    early = await post(client, "/api/apple-tvs/pair/skip", {"session_id": sid})
    assert early.status == 409 and await early.json() == {"error": "wrong_step"}
    bad_pin = await post(client, "/api/apple-tvs/pair/finish", {"session_id": sid, "pin": "12a4"})
    assert bad_pin.status == 400 and await bad_pin.json() == {"error": "bad_pin"}
    wrong = await post(client, "/api/apple-tvs/pair/finish", {"session_id": sid, "pin": "9999"})
    assert wrong.status == 422 and await wrong.json() == {"error": "pin_mismatch"}
    stale = await post(client, "/api/apple-tvs/pair/finish", {"session_id": "nope", "pin": "1234"})
    assert stale.status == 409 and await stale.json() == {"error": "no_session"}
    extra = await post(client, "/api/apple-tvs/pair/cancel", {"surprise": 1})
    assert extra.status == 400


async def test_one_pairing_at_a_time_across_the_receiver_and_apple_tvs(aiohttp_client, rig):
    client = await client_for(aiohttp_client, rig)
    await post(client, "/api/receiver/discover")
    await post(client, "/api/receiver/pair/start", {"receiver": "AA:BB:CC:DD:EE:01"})
    await post(client, "/api/apple-tvs/discover")
    busy = await post(client, "/api/apple-tvs/pair/start", {"device": "ATV-LIVING", "protocol": "airplay"})
    assert busy.status == 409 and await busy.json() == {"error": "busy"}
    await post(client, "/api/receiver/pair/cancel")
    sid = (await (await post(client, "/api/apple-tvs/pair/start",
                             {"device": "ATV-LIVING", "protocol": "airplay"})).json())["session_id"]
    assert sid
    other = await post(client, "/api/receiver/pair/start", {"receiver": "AA:BB:CC:DD:EE:01"})
    assert other.status == 409 and await other.json() == {"error": "busy"}


async def test_cancel_drops_the_session_and_keeps_nothing(aiohttp_client, rig):
    client = await client_for(aiohttp_client, rig)
    await post(client, "/api/apple-tvs/discover")
    rig.fake.finish_script.append(AIR)
    sid = (await (await post(client, "/api/apple-tvs/pair/start",
                             {"device": "ATV-LIVING", "protocol": "airplay"})).json())["session_id"]
    await post(client, "/api/apple-tvs/pair/finish", {"session_id": sid, "pin": "1234"})
    assert (await post(client, "/api/apple-tvs/pair/cancel")).status == 200
    assert await (await client.get("/api/apple-tvs")).json() == {"devices": [], "max": 5}


async def test_too_many_is_409(aiohttp_client, rig, monkeypatch):
    monkeypatch.setattr("director.apple_tv_setup.MAX_DEVICES", 0)
    client = await client_for(aiohttp_client, rig)
    await post(client, "/api/apple-tvs/discover")
    resp = await post(client, "/api/apple-tvs/pair/start", {"device": "ATV-LIVING", "protocol": "airplay"})
    assert resp.status == 409 and await resp.json() == {"error": "too_many"}


@pytest.mark.parametrize("path,body", MUTATING)
async def test_a_cross_origin_post_is_403(aiohttp_client, rig, path, body):
    client = await client_for(aiohttp_client, rig)
    resp = await post(client, path, body, headers={"Origin": "http://evil.example"})
    assert resp.status == 403
    assert rig.fake.scans == [] and rig.fake.handlers == []


async def test_a_cross_origin_delete_is_403(aiohttp_client, rig):
    client = await client_for(aiohttp_client, rig)
    await add_living_room(client, rig)
    resp = await client.delete("/api/apple-tvs/living-room", headers={"Origin": "http://evil.example"})
    assert resp.status == 403 and rig.store.library.get("living-room") is not None


async def test_removing_a_device_in_use_is_409_with_the_names(aiohttp_client, rig):
    client = await client_for(aiohttp_client, rig)
    await add_living_room(client, rig)
    rig.used = True
    resp = await client.delete("/api/apple-tvs/living-room")
    assert resp.status == 409
    assert await resp.json() == {"error": "in_use", "sources": ["TV now"], "rules": ["TV time"]}
    assert rig.store.library.get("living-room") is not None


async def test_removing_an_unused_device_drops_it_and_its_link(aiohttp_client, rig):
    client = await client_for(aiohttp_client, rig)
    await add_living_room(client, rig)
    link = rig.fake.links[-1]
    resp = await client.delete("/api/apple-tvs/living-room")
    assert resp.status == 200 and await resp.json() == {"ok": True}
    await settle()
    assert rig.store.library.get("living-room") is None and rig.store.creds("living-room") is None
    assert link.closed
    missing = await client.delete("/api/apple-tvs/living-room")
    assert missing.status == 404 and await missing.json() == {"error": "not_found"}


async def test_apps_need_the_companion_pairing(aiohttp_client, rig):
    client = await client_for(aiohttp_client, rig)
    await add_living_room(client, rig, companion=False)
    resp = await client.get("/api/apple-tvs/living-room/apps")
    assert resp.status == 409 and await resp.json() == {"error": "not_paired"}
    refresh = await post(client, "/api/apple-tvs/living-room/apps/refresh")
    assert refresh.status == 409 and await refresh.json() == {"error": "not_paired"}
    unknown = await client.get("/api/apple-tvs/nope/apps")
    assert unknown.status == 404


async def test_apps_list_the_installed_apps_and_refresh_reloads_them(aiohttp_client, rig):
    rig.fake.app_list = [("com.netflix.Netflix", "Netflix"), ("com.apple.TVWatchList", "TV")]
    client = await client_for(aiohttp_client, rig)
    await add_living_room(client, rig)
    body = await (await client.get("/api/apple-tvs/living-room/apps")).json()
    assert body == {"apps": [{"bundle_id": "com.netflix.Netflix", "name": "Netflix"},
                             {"bundle_id": "com.apple.TVWatchList", "name": "TV"}]}
    rig.fake.app_list = [("com.google.ios.youtube", "YouTube")]
    fresh = await (await post(client, "/api/apple-tvs/living-room/apps/refresh")).json()
    assert fresh == {"apps": [{"bundle_id": "com.google.ios.youtube", "name": "YouTube"}]}


async def test_artwork_is_a_small_jpeg_or_404(aiohttp_client, rig):
    client = await client_for(aiohttp_client, rig)
    await add_living_room(client, rig)
    none = await client.get("/api/apple-tvs/living-room/artwork")
    assert none.status == 404
    buf = io.BytesIO()
    Image.new("RGB", (1920, 1080), (200, 40, 40)).save(buf, format="PNG")
    rig.fake.artwork_bytes = buf.getvalue()
    rig.fake.playing = FakePlaying(state="Playing", title="Woe’s Hollow", hash="art-1")
    await rig.clock.advance(15)
    resp = await client.get("/api/apple-tvs/living-room/artwork")
    assert resp.status == 200 and resp.content_type == "image/jpeg"
    assert resp.headers["Cache-Control"] == "no-store"
    image = Image.open(io.BytesIO(await resp.read()))
    assert max(image.size) <= 160 and image.size == (160, 90)


async def test_the_credentials_never_appear_in_any_response_or_log(aiohttp_client, rig, caplog):
    """The sentinel sweep: both codes, a re-pair, the app list, then every read route."""
    rig.fake.app_list = [("com.netflix.Netflix", "Netflix")]
    bodies: list[str] = []

    async def record(resp):
        bodies.append(await resp.text())
        return resp

    with caplog.at_level(logging.DEBUG):
        client = await client_for(aiohttp_client, rig)
        await record(await post(client, "/api/apple-tvs/scan", {"ip": "192.168.4.40"}))
        await add_living_room(client, rig)
        rig.fake.finish_script.append(AIR)
        sid = (await (await record(await post(client, "/api/apple-tvs/pair/start",
                                              {"device": "living-room", "protocol": "airplay"}))).json())["session_id"]
        await record(await post(client, "/api/apple-tvs/pair/finish", {"session_id": sid, "pin": "9999"}))
        await record(await post(client, "/api/apple-tvs/pair/finish", {"session_id": sid, "pin": "1234"}))
        await record(await post(client, "/api/apple-tvs/pair/skip", {"session_id": sid}))
        await settle()
        for path in ("/api/apple-tvs", "/api/apple-tvs/living-room/apps", "/api/apple-tvs/living-room/artwork"):
            await record(await client.get(path))
        await record(await post(client, "/api/apple-tvs/living-room/apps/refresh"))
        await record(await post(client, "/api/apple-tvs/pair/cancel"))
    assert all(s not in body for body in bodies for s in (AIR, COMP))
    assert AIR not in caplog.text and COMP not in caplog.text
    creds = rig.store.creds("living-room")
    assert (creds.airplay.reveal(), creds.companion.reveal()) == (AIR, COMP)  # they really were in play
