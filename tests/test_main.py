"""Entrypoint argument handling."""

import os

import pytest
import yaml

from director.__main__ import main as _main
from tests.test_config import VALID


HOST_IPS = ["192.168.1.10"]  # the test config's bind address: pretend this host owns it


def main(argv, host_ips=lambda: HOST_IPS):
    return _main(argv, host_ips=host_ips)


def test_debug_flag_is_rejected(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--config", str(tmp_path / "x.yaml"), "--debug"])
    assert exc.value.code != 0
    assert "debug" in capsys.readouterr().err


def test_check_config_passes_without_credentials(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("HOMEVIEW_CREDS", raising=False)
    monkeypatch.delenv("HOMEVIEW_CREDS_FILE", raising=False)
    path = tmp_path / "director.yaml"
    path.write_text(yaml.safe_dump(VALID))
    assert main(["--config", str(path), "--check-config"]) == 0
    assert "ok" in capsys.readouterr().out


def test_invalid_config_exits_nonzero_naming_field(tmp_path, capsys):
    path = tmp_path / "director.yaml"
    path.write_text(yaml.safe_dump({**VALID, "hls": {"bind_ip": "0.0.0.0"}}))
    assert main(["--config", str(path), "--check-config"]) == 2
    assert "hls.bind_ip" in capsys.readouterr().err


def test_missing_credentials_exit_nonzero(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("HOMEVIEW_CREDS", raising=False)
    monkeypatch.delenv("HOMEVIEW_CREDS_FILE", raising=False)
    path = tmp_path / "director.yaml"
    path.write_text(yaml.safe_dump(VALID))
    assert main(["--config", str(path)]) == 2
    assert "credentials" in capsys.readouterr().err


# ---- web UI wiring -------------------------------------------------------------

OWN_HOST = {"Host": "192.168.1.10:8780"}  # the test config's API bind address; the guard rejects other Hosts

def _boot(cfg):
    """A managed boot: the YAML device with env credentials, as before the wizard."""
    from director.config import Credentials
    from director.receiver_runtime import ReceiverBoot, ReceiverRuntime

    return ReceiverBoot(True, ReceiverRuntime("HomeView", cfg.device, Credentials("x"), cfg.hls.bind_ip))


def _cfg(tmp_path, **extra):
    from director.config import Config

    return Config.model_validate({**VALID, "state_path": str(tmp_path / "data" / "state.json"),
                                  "hls": {**VALID["hls"], "out_dir": str(tmp_path / "hls")}, **extra})


def test_settings_path_defaults_to_a_sibling_of_state_path(tmp_path):
    cfg = _cfg(tmp_path)
    assert cfg.resolved_settings_path == str(tmp_path / "data" / "settings.json")


def test_settings_path_can_be_set_explicitly(tmp_path):
    cfg = _cfg(tmp_path, settings_path=str(tmp_path / "elsewhere.json"))
    assert cfg.resolved_settings_path == str(tmp_path / "elsewhere.json")


async def test_corrupt_settings_file_at_boot_still_serves_the_yaml_values(aiohttp_client, tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    from director.__main__ import build_services
    from director.clock import SystemClock
    from director.config import Credentials

    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "settings.json").write_text("{corrupt")
    services = build_services(_cfg(tmp_path), _boot(_cfg(tmp_path)), SystemClock(), tmp_path / "web", "9.9.9")
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    data = await (await client.get("/api/settings")).json()
    assert data["settings_version"] == 0 and data["settings"]["sources"][0]["url"] == VALID["source_url"]
    status = await (await client.get("/api/status")).json()
    assert status["version"] == "9.9.9" and status["enabled"] is True and status["state"] == "idle"
    assert (await client.get("/healthz")).status == 200


async def test_saved_settings_survive_a_reboot_and_reach_the_runner(aiohttp_client, tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    import json

    from director.__main__ import build_services
    from director.clock import SystemClock
    from director.config import Credentials

    cfg = _cfg(tmp_path)
    first = await aiohttp_client(
        build_services(cfg, _boot(cfg), SystemClock(), None, "1").api_app, headers=OWN_HOST)
    current = await (await first.get("/api/settings")).json()
    new = {**current["settings"], "enabled": False, "retry_count": 7}
    resp = await first.put("/api/settings", data=json.dumps({"settings_version": 0, "settings": new}),
                           headers={"Content-Type": "application/json"})
    assert resp.status == 200
    services = build_services(cfg, _boot(cfg), SystemClock(), None, "1")
    assert services.runner.status()["enabled"] is False
    rebooted = await aiohttp_client(services.api_app, headers=OWN_HOST)
    again = await (await rebooted.get("/api/settings")).json()
    assert again["settings_version"] == 1 and again["settings"]["retry_count"] == 7


# ---- Home Assistant wiring (v3) ---------------------------------------------------------


def _build(cfg, environ=None):
    from director.__main__ import build_services
    from director.clock import SystemClock
    from director.config import Credentials

    return build_services(cfg, _boot(cfg), SystemClock(), None, "1", environ=environ or {})


def _show_remuxer(services):
    """The remuxer a show's source gets: one per source, built from the runner's factory."""
    from pathlib import Path

    return services.runner._driver._source_remuxers(Path("/hls/src-0"))


async def test_without_ha_config_status_is_unconfigured_and_ha_rules_never_match(tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    from director.evaluator import Inputs, advance_ha, desired
    from director.rules import Rule

    services = _build(_cfg(tmp_path))
    assert services.ha.status == "unconfigured"
    assert services.runner.status()["ha"] == "unconfigured"
    noise = Rule.model_validate({"id": "noise", "name": "Noise", "enabled": True, "source_id": "camera",
                                 "trigger": {"type": "ha_state", "entity_id": "binary_sensor.noise",
                                             "match": {"equals": "unknown"}}})
    clock_now = services.runner.status()["sunset_today"]
    history = advance_ha({}, [noise], services.ha.states(), services.ha.connected, clock_now)
    assert history == {}


async def test_ha_config_with_a_missing_token_logs_and_reports_unconfigured(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    cfg = _cfg(tmp_path, ha={"url": "http://ha.lan:8123", "token_env": "HA_TOKEN"})
    services = _build(cfg, environ={})
    assert services.ha.status == "unconfigured"
    assert "HA_TOKEN" in caplog.text


async def test_ha_config_with_a_token_builds_a_client_subscribed_to_the_rules_entities(tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    import json

    from director.ha import HaClient

    (tmp_path / "data").mkdir()
    body = {"enabled": True, "retry_count": 3,
            "sources": [{"id": "camera", "name": "Camera", "url": VALID["source_url"], "crop": None}],
            "rules": [{"id": "noise", "name": "Noise", "enabled": True, "source_id": "camera",
                       "trigger": {"type": "ha_state", "entity_id": "binary_sensor.noise",
                                   "match": {"equals": "on"}, "hold_after_min": 5, "max_min": None},
                       "active_hours": None}]}
    (tmp_path / "data" / "settings.json").write_text(json.dumps({"version": 1, "schema": 2, "settings": body}))
    cfg = _cfg(tmp_path, ha={"url": "http://ha.lan:8123", "token_env": "HA_TOKEN"})
    services = _build(cfg, environ={"HA_TOKEN": "SENTINEL-TOKEN"})
    assert isinstance(services.ha, HaClient)
    assert services.ha.status == "disconnected"
    assert services.ha.entities == frozenset({"binary_sensor.noise"})


def test_version_prefers_the_env_var_then_package_metadata(monkeypatch):
    from director.__main__ import resolve_version

    monkeypatch.setenv("HOMEVIEW_VERSION", "abc1234")
    assert resolve_version() == "abc1234"
    monkeypatch.delenv("HOMEVIEW_VERSION")
    assert resolve_version() not in ("", "abc1234")


async def test_the_wired_api_enforces_the_default_host_allowlist(aiohttp_client, tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    from director.__main__ import build_services
    from director.clock import SystemClock
    from director.config import Credentials

    client = await aiohttp_client(build_services(_cfg(tmp_path), _boot(_cfg(tmp_path)), SystemClock(), None, "1").api_app)
    assert (await client.get("/api/settings")).status == 403  # the test client's Host is a random loopback port
    assert (await client.get("/api/settings", headers={"Host": "192.168.1.10:8780"})).status == 200
    assert (await client.get("/api/settings", headers={"Host": "homeview.example"})).status == 403
    assert (await client.get("/healthz")).status == 200


async def test_an_ha_rule_saves_without_ha_config_but_never_matches(aiohttp_client, tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    import json

    services = _build(_cfg(tmp_path))
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    current = await (await client.get("/api/settings")).json()
    assert current["info"]["ha"] == "unconfigured"
    noise = {"id": None, "name": "Noise", "enabled": True, "source_id": "camera", "active_hours": None,
             "trigger": {"type": "ha_state", "entity_id": "binary_sensor.noise", "match": {"equals": "on"},
                         "hold_after_min": 5, "max_min": None}}
    new = {**current["settings"], "rules": [noise, *current["settings"]["rules"]]}
    resp = await client.put("/api/settings", data=json.dumps({"settings_version": 0, "settings": new}),
                            headers={"Content-Type": "application/json"})
    assert resp.status == 200
    status = await (await client.get("/api/status")).json()
    assert status["ha"] == "unconfigured" and status["current"] is None


async def test_the_ha_connector_accepts_a_get_states_reply_larger_than_aiohttps_4mb_default(aiohttp_server):
    from aiohttp import WSMsgType, web

    from director.ha_connect import WsConnector

    big = "x" * (5 * 1024 * 1024)

    async def handler(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_str(big)
        await ws.close()
        return ws

    app = web.Application()
    app.router.add_get("/api/websocket", handler)
    server = await aiohttp_server(app)
    connector = WsConnector()
    try:
        ws = await connector(str(server.make_url("/api/websocket")))
        msg = await ws.receive()
        assert msg.type == WSMsgType.TEXT and len(msg.data) == len(big)
        await ws.close()
    finally:
        await connector.close()


# ---- info cards (wiring) ------------------------------------------------------------------


async def test_cards_are_wired_with_tiles_under_the_state_dir_and_the_yaml_key_env(tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    cfg = _cfg(tmp_path, ha={"url": "http://ha.lan:8123", "token_env": "HA_TOKEN"},
               map_tiles={"key_env": "TILE_KEY"})
    services = _build(cfg, environ={"HA_TOKEN": "SENTINEL-TOKEN", "TILE_KEY": "SENTINEL-TILE-KEY"})
    kit = services.card_kit
    assert kit.images is not None and kit.camera is not None
    assert kit.ha.connected is services.ha.connected and kit.ha.home == services.ha.home  # the routed view over HA
    assert kit.key_env == "TILE_KEY" and kit.api_key() == "SENTINEL-TILE-KEY"
    assert kit.tiles._root == tmp_path / "data" / "tiles"
    assert _show_remuxer(services)._card_feeds == kit.feed
    await services.close()


async def test_without_ha_cards_have_no_picture_source(tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    services = _build(_cfg(tmp_path))
    assert services.card_kit.images is None and services.card_kit.camera is None
    assert services.card_kit.api_key() is None
    await services.close()


async def test_the_wired_api_previews_a_saved_card(aiohttp_client, tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    import json

    services = _build(_cfg(tmp_path))
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    current = await (await client.get("/api/settings")).json()
    card = {"id": None, "name": "Delivery", "kind": "card",
            "card": {"title": "Delivery", "fields": [], "highlight_field": None, "image_entity": None, "map": None}}
    new = {**current["settings"], "sources": [*current["settings"]["sources"], card]}
    resp = await client.put("/api/settings", data=json.dumps({"settings_version": 0, "settings": new}),
                            headers={"Content-Type": "application/json"})
    assert resp.status == 200
    snap = await client.get("/api/snapshot?source_id=delivery")
    assert snap.status == 200 and snap.content_type == "image/jpeg"
    await services.close()


# ---- receiver setup wiring (wizard) ---------------------------------------------------------


def _unconfigured_cfg(tmp_path):
    from director.config import Config

    data = {k: v for k, v in VALID.items() if k != "device"}
    return Config.model_validate({**data, "state_path": str(tmp_path / "data" / "state.json"),
                                  "hls": {"port": 8765, "out_dir": str(tmp_path / "hls")}})


class FakeSites:
    def __init__(self):
        self.started = []

    async def __call__(self, app, host, port):
        self.started.append((host, port))

        class Site:
            async def cleanup(self_inner):
                self.started.append(("cleanup", host))

        return Site()


async def test_an_unconfigured_boot_serves_the_api_and_reports_unconfigured(aiohttp_client, tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    from director.__main__ import build_services
    from director.clock import SystemClock
    from director.receiver_runtime import resolve_receiver

    cfg = _unconfigured_cfg(tmp_path)
    boot = resolve_receiver(cfg, {}, tmp_path / "data")
    sites = FakeSites()
    services = build_services(cfg, boot, SystemClock(), None, "1", environ={}, start_site=sites)
    await services.slot.apply(boot.runtime)
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    status = await (await client.get("/api/status")).json()
    assert status["receiver"] == "unconfigured" and status["state"] == "unconfigured"
    receiver = await (await client.get("/api/receiver")).json()
    assert receiver["configured"] is False and receiver["managed_by_config"] is False
    info = (await (await client.get("/api/settings")).json())["info"]
    assert info["device_name"] is None and info["device_ip"] is None
    assert (await client.post("/play-now")).status == 409
    assert sites.started == []  # no HLS listener until a receiver is set up
    await services.close()


async def test_a_wizard_boot_serves_hls_on_the_saved_address(aiohttp_client, tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    from director.__main__ import build_services
    from director.clock import SystemClock
    from director.config import Credentials
    from director.receiver_runtime import resolve_receiver
    from director.receiver_store import save
    from tests.test_receiver_store import RECORD

    cfg = _unconfigured_cfg(tmp_path)
    save(tmp_path / "data", RECORD, Credentials("SENTINEL-SECRET-7f3a9c"))
    boot = resolve_receiver(cfg, {}, tmp_path / "data")
    sites = FakeSites()
    services = build_services(cfg, boot, SystemClock(), None, "1", environ={}, start_site=sites)
    await services.slot.apply(boot.runtime)
    assert sites.started == [(RECORD.bind_ip, 8765)]
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    status = await (await client.get("/api/status")).json()
    assert status["receiver"] == "ready" and status["state"] == "idle"
    receiver = await (await client.get("/api/receiver")).json()
    assert receiver == {"configured": True, "managed_by_config": False, "name": "Living Room", "ip": RECORD.ip,
                        "model": "HomeAccessory17,1", "bind_ip": RECORD.bind_ip, "client_name": RECORD.client_name}
    info = (await (await client.get("/api/settings")).json())["info"]
    assert info["device_name"] == "Living Room" and info["device_ip"] == RECORD.ip
    assert _show_remuxer(services)._base_url() == f"http://{RECORD.bind_ip}:8765"
    await services.close()


async def test_a_managed_boot_is_ready_and_read_only(aiohttp_client, tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    cfg = _cfg(tmp_path)
    services = _build(cfg)
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    assert (await (await client.get("/api/status")).json())["receiver"] == "ready"
    receiver = await (await client.get("/api/receiver")).json()
    assert receiver["managed_by_config"] is True
    resp = await client.post("/api/receiver/discover")
    assert resp.status == 409 and (await resp.json())["error"] == "managed_by_config"
    await services.close()


def test_env_credentials_without_a_device_exit_nonzero(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOMEVIEW_CREDS", "x")
    monkeypatch.delenv("HOMEVIEW_CREDS_FILE", raising=False)
    path = tmp_path / "director.yaml"
    data = {k: v for k, v in VALID.items() if k != "device"}
    path.write_text(yaml.safe_dump({**data, "state_path": str(tmp_path / "state.json")}))
    assert main(["--config", str(path)]) == 2
    assert "device" in capsys.readouterr().err


@pytest.mark.parametrize("client_name", [None, "Den Director"])
def test_boot_sets_the_pairing_name_once_from_the_receiver(tmp_path, client_name):
    """W3: Apple TV links read AIRPLAY_CLIENT_NAME and never write it, so boot sets it."""
    from director.__main__ import set_boot_client_name
    from director.config import Credentials, DeviceConfig
    from director.receiver_runtime import ReceiverRuntime

    environ: dict[str, str] = {}
    runtime = None if client_name is None else ReceiverRuntime(
        "Den", DeviceConfig(ip="192.0.2.200", client_name=client_name), Credentials("x"), "192.0.2.15")
    set_boot_client_name(runtime, environ)
    assert environ == {"AIRPLAY_CLIENT_NAME": client_name or "HomeStage"}


# ---- Now Playing wiring -----------------------------------------------------------------------


async def test_now_playing_is_wired_to_the_runner_the_cards_and_the_shared_pairing_gate(tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    services = _build(_cfg(tmp_path))
    service = services.now_playing
    assert services.runner._now_playing._apple_tv is service  # through the hub
    assert services.card_kit.now_playing.live is services.runner._now_playing
    assert services.apple_tv_setup._gate is services.setup._gate  # one pairing at a time, across both
    assert service._store._dir == tmp_path / "data"
    service._on_change()  # reaches the runner without raising
    await services.close()
    assert service._closed


async def test_the_wired_api_lists_apple_tvs_and_refuses_now_playing_on_an_unknown_one(aiohttp_client, tmp_path,
                                                                                       monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    import json

    services = _build(_cfg(tmp_path))
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    assert await (await client.get("/api/apple-tvs")).json() == {"devices": [], "max": 5}
    current = await (await client.get("/api/settings")).json()
    source = {"id": None, "name": "TV now", "kind": "now_playing", "now_playing": {"device_id": "living-room"}}
    new = {**current["settings"], "sources": [*current["settings"]["sources"], source]}
    resp = await client.put("/api/settings", data=json.dumps({"settings_version": 0, "settings": new}),
                            headers={"Content-Type": "application/json"})
    assert resp.status == 422
    await services.close()


async def test_the_wired_icon_api_accepts_uploads_only_for_reported_apps(aiohttp_client, tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    import io
    from pathlib import Path

    from PIL import Image

    from director.apple_tv_store import AppleTv, AppleTvCreds, AppleTvStore, Paired
    from director.config import Credentials

    cfg = _cfg(tmp_path)
    data = Path(cfg.state_path).parent
    store = AppleTvStore(data)
    store.save_device(AppleTv(id="den", name="Den", address="192.0.2.7", paired=Paired(airplay=True, companion=False)),
                      AppleTvCreds(Credentials("AIR")))
    store.note_app("den", "com.example.player", "Example+")
    services = _build(cfg)
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    listing = await (await client.get("/api/app-icons")).json()
    assert listing == {"apps": [{"bundle_id": "com.example.player", "name": "Example+", "source": None}]}
    out = io.BytesIO()
    Image.new("RGB", (128, 128), (10, 20, 30)).save(out, "PNG")
    assert (await client.put("/api/app-icons/com.example.player", data=out.getvalue())).status == 200
    assert (await client.put("/api/app-icons/com.example.other", data=out.getvalue())).status == 404
    assert (data / "app-icons/uploads/com.example.player.png").is_file()
    assert services.icons.icon_for("com.example.player").size == (512, 512)
    # the card draws it: the no-art icon's middle shows the upload
    from dataclasses import replace

    from director.card.np_layout import Icon, layout_now_playing
    from director.card.np_render import metrics
    from tests.np_scenes import DEVICE, NOW, NP_SCENES

    state = replace(NP_SCENES["np-noart"].state, app_id="com.example.player")
    np_kit = services.card_kit.now_playing
    assert np_kit.icons is not None  # the kit carries the resolver; frames read it on the loop (np_inputs)
    frame = np_kit.preview.render(state, NOW, artwork=None, device=DEVICE, icon=np_kit.icons(state.app_id))
    k = frame.image.width / 1088
    icon = next(op for op in layout_now_playing(frame.content, *metrics(2 * k)).static if isinstance(op, Icon))
    middle = (round((icon.x + icon.side / 2) * k), round((icon.y + icon.side / 2) * k))
    assert frame.image.getpixel(middle) == (10, 20, 30)
    await services.close()


async def test_now_playing_goes_through_the_hub_for_the_runner_and_the_cards(tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    from director.ha_now_playing import NowPlayingHub

    services = _build(_cfg(tmp_path))
    hub = services.runner._now_playing
    assert isinstance(hub, NowPlayingHub) and services.card_kit.now_playing.live is hub
    assert hub._apple_tv is services.now_playing and hub._ha is services.ha_now_playing
    await services.close()


def test_reported_apps_include_the_ha_players_by_name(tmp_path):
    from director.__main__ import reported_apps
    from director.apple_tv_store import AppleTvStore

    store = AppleTvStore(tmp_path)
    assert reported_apps(store, lambda: {"ha.kitchen_speaker": "Kitchen Speaker"}) == {
        "ha.kitchen_speaker": "Kitchen Speaker"}


async def test_the_wired_api_answers_ha_players_before_the_static_catch_all(aiohttp_client, tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    services = _build(_cfg(tmp_path))
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    resp = await client.get("/api/ha-players/media_player.den_tv")
    assert resp.status == 404 and await resp.json() == {"error": "not_found"}
    await services.close()


async def test_camera_streams_reach_the_remuxer_only_through_the_ha_pictures_camera(tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    from director.ha_camera import HaCamera

    (tmp_path / "data").mkdir()
    cfg = _cfg(tmp_path, ha={"url": "http://ha.lan:8123", "token_env": "HA_TOKEN"})
    services = _build(cfg, environ={"HA_TOKEN": "SENTINEL-TOKEN"})
    streams = _show_remuxer(services)._camera_streams
    assert isinstance(streams.__self__, HaCamera) and streams.__self__ is services.card_kit.camera
    assert _show_remuxer(services)._overlay_feeds == services.card_kit.overlay_feed
    bare = _build(_cfg(tmp_path))
    assert _show_remuxer(bare)._camera_streams is None


# ---- seamless switching -------------------------------------------------------------------------


async def test_the_runner_gets_a_splicer_and_per_source_remuxers_and_the_wizard_the_shared_one(tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    from pathlib import Path

    from director.remuxer import Remuxer
    from director.splicer import Splicer

    cfg = _cfg(tmp_path)
    services = _build(cfg)
    driver = services.runner._driver
    assert isinstance(driver._splicer, Splicer)
    driver._splicer.open()
    session_dir = driver._splicer.session_dir
    assert session_dir.parent == Path(cfg.hls.out_dir) and driver._splicer.source_dir(3) == session_dir / "src-3"
    assert driver._splicer._base_url == services.slot.base_url  # its URLs follow the receiver slot too
    rmx = driver._source_remuxers(session_dir / "src-3")
    assert isinstance(rmx, Remuxer) and rmx._out_dir == session_dir / "src-3"
    assert rmx._card_feeds == services.card_kit.feed and rmx._hold_feeds == services.card_kit.hold_feed
    wizard = services.setup._remuxer
    assert isinstance(wizard, Remuxer) and wizard._out_dir == Path(cfg.hls.out_dir)
    assert rmx._base_url == wizard._base_url  # both follow the receiver slot
    await driver._splicer.close()
    await services.close()


# ---- NWS weather alerts wiring ----------------------------------------------------------

ALERT_ACTIVITY = {"id": None, "name": "Weather alerts", "enabled": True, "entity": "nws.alerts",
                  "template": {"type": "alert", "min_severity": "Moderate"}, "active_when": None}


class _NwsScript:
    """A fake NwsFetch: every URL asked for is recorded; the reply is the same each time."""

    def __init__(self, status: int = 200, body: bytes | None = None) -> None:
        from pathlib import Path

        self.reply = (status, body if body is not None else (Path(__file__).parent / "fixtures" / "nws"
                                                             / "alerts_mixed.json").read_bytes())
        self.calls: list[str] = []

    @property
    def alert_calls(self) -> list[str]:
        return [url for url in self.calls if "/alerts/active" in url]

    async def __call__(self, url: str):
        from director.nws.fetch import NwsReply

        self.calls.append(url)
        return NwsReply(*self.reply)


def _build_nws(cfg, fetch):
    from director.__main__ import build_services
    from director.clock import SystemClock

    return build_services(cfg, _boot(cfg), SystemClock(), None, "1", environ={}, nws_fetch=fetch)


async def _put_activities(client, *activities):
    import json

    current = await (await client.get("/api/settings")).json()
    body = {"settings_version": current["settings_version"], "settings": {**current["settings"],
                                                                         "activities": list(activities)}}
    return await client.put("/api/settings", data=json.dumps(body), headers={"Content-Type": "application/json"})


async def test_saving_an_alert_activity_wakes_the_poller_and_the_board_then_shows_the_alert(
        aiohttp_client, tmp_path, monkeypatch):
    import asyncio
    from datetime import datetime, timezone

    from director.activities.select import Selected
    from tests.fakes import settle

    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    fetch = _NwsScript()
    services = _build_nws(_cfg(tmp_path), fetch)
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    poller = asyncio.create_task(services.alerts.run())
    await settle()
    assert fetch.calls == []  # no activity reads the alerts yet
    assert (await _put_activities(client, ALERT_ACTIVITY)).status == 200
    await settle()
    assert len(fetch.alert_calls) == 1 and "/alerts/active?point=41.0041,-122.4014" in fetch.alert_calls[0]
    shown = services.card_kit.board.select(datetime(2026, 12, 14, 18, 0, tzinfo=timezone.utc), {"alert"})
    assert isinstance(shown, Selected) and shown.activity.entity == "nws.alerts"
    poller.cancel()
    await asyncio.gather(poller, return_exceptions=True)
    await services.close()


# ---- the calendar agenda wiring ---------------------------------------------------------

AGENDA_RULE = {"id": None, "name": "Agenda", "enabled": True, "source_id": "camera", "active_hours": None,
               "trigger": {"type": "ha_state", "entity_id": "agenda.today", "match": {"above": 0},
                           "hold_after_min": 0, "max_min": None}}


async def _put_settings(client, **fields):
    import json

    current = await (await client.get("/api/settings")).json()
    body = {"settings_version": current["settings_version"], "settings": {**current["settings"], **fields}}
    return await client.put("/api/settings", data=json.dumps(body), headers={"Content-Type": "application/json"})


async def test_saving_calendars_and_an_agenda_rule_starts_the_poller_and_serves_agenda_today(
        aiohttp_client, tmp_path, monkeypatch):
    import asyncio

    from director.__main__ import build_services
    from director.clock import SystemClock
    from director.ha import EntityData
    from tests.fakes import settle

    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    calls = []

    async def fetch(calendars, start, end):
        calls.append(tuple(calendars))
        return {"calendar.family": {"events": [{"summary": "Dentist", "start": start.isoformat(),
                                                "end": end.isoformat()}]}}

    from director.ha import NullHa

    monkeypatch.setattr(NullHa, "entity",  # HA knows the calendar (the poller skips one it has never heard of)
                        lambda _self, eid: EntityData("off", {}) if eid.startswith("calendar.") else None)
    cfg = _cfg(tmp_path)
    services = build_services(cfg, _boot(cfg), SystemClock(), None, "1", environ={}, agenda_fetch=fetch)
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    poller = asyncio.create_task(services.agenda.run())
    await settle()
    assert calls == []  # nothing reads the agenda yet
    assert (await _put_settings(client, calendars=["calendar.family"])).status == 200
    await settle()
    assert calls == []  # calendars alone do not want it
    assert (await _put_settings(client, calendars=["calendar.family"], rules=[AGENDA_RULE])).status == 200
    await settle()
    assert calls == [("calendar.family",)]
    assert services.agenda.entity("agenda.today").state == "1"
    poller.cancel()
    await asyncio.gather(poller, return_exceptions=True)
    await services.close()


# ---- the briefing card wiring ------------------------------------------------------------

BRIEFING_SOURCE = {"id": None, "name": "Morning", "kind": "card",
                   "card": {"title": "Morning", "layout": "briefing", "briefing": {"temperature_unit": "celsius"}}}


class _OpenMeteoScript:
    """A fake forecast or air fetch: the recorded reply, and every point asked for."""

    def __init__(self, fixture: str) -> None:
        from pathlib import Path

        self.body = (Path(__file__).parent / "fixtures" / "weather" / f"{fixture}.json").read_bytes()
        self.calls: list[tuple[float, float]] = []

    async def __call__(self, lat: float, lon: float):
        from director.weather.fetch import WeatherReply

        self.calls.append((lat, lon))
        return WeatherReply(200, self.body)


async def test_a_saved_briefing_card_starts_its_fetches_and_deleting_it_stops_them(
        aiohttp_client, tmp_path, monkeypatch):
    import asyncio
    from datetime import datetime, timezone

    from director.__main__ import build_services
    from director.ha import EntityData, NullHa
    from tests.fakes import FakeClock, settle

    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    monkeypatch.setattr(NullHa, "entity",
                        lambda _self, eid: EntityData("off", {}) if eid.startswith("calendar.") else None)
    days = []

    async def calendars(asked, start, end):
        days.append(start.day)
        return {calendar: {"events": []} for calendar in asked}

    cfg, clock = _cfg(tmp_path), FakeClock(datetime(2027, 3, 1, 18, 0, tzinfo=timezone.utc))
    forecast, air = _OpenMeteoScript("forecast"), _OpenMeteoScript("air_quality")
    services = build_services(cfg, _boot(cfg), clock, None, "1", environ={}, agenda_fetch=calendars,
                              forecast_reply=forecast, air_reply=air)
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    pollers = [asyncio.create_task(p.run())
               for p in (services.forecast, services.air, services.agenda, services.tomorrow)]
    heard: list = []
    services.card_kit.ha.add_listener(lambda: heard.append(1))
    await settle()
    assert (await _put_settings(client, calendars=["calendar.family"])).status == 200
    await settle()
    assert forecast.calls == [] and air.calls == [] and days == []

    sources = (await (await client.get("/api/settings")).json())["settings"]["sources"]
    assert (await _put_settings(client, sources=[*sources, BRIEFING_SOURCE])).status == 200
    await settle()

    assert len(forecast.calls) == 1 and len(air.calls) == 1 and sorted(days) == [1, 2]
    view = services.card_kit.ha  # what the card feeds and previews read
    assert view.entity("briefing.forecast") is not None and view.entity("briefing.air_quality").state == "62"
    assert view.entity("briefing.day").attributes["day"].today == () and heard

    moved = {"lat": 41.2, "lon": -122.6, "tz": "America/Denver"}
    assert (await _put_location(client, moved)).status == 200
    await settle()
    assert forecast.calls[-1] == (41.2, -122.6) and air.calls[-1] == (41.2, -122.6)

    assert (await _put_settings(client, sources=sources)).status == 200
    await settle()
    before = len(forecast.calls), len(air.calls), len(days)
    await clock.advance(2 * 3600)
    assert (len(forecast.calls), len(air.calls), len(days)) == before
    for task in pollers:
        task.cancel()
    await asyncio.gather(*pollers, return_exceptions=True)
    await services.close()


# ---- the built-in sports scores wiring --------------------------------------------------

KNICKS_ACTIVITY = {"id": None, "name": "Knicks", "enabled": True, "entity": "sports.nba_18",
                   "template": {"type": "score", "note_attribute": None}, "active_when": None}


class _SportsScript:
    """A fake ESPN scoreboard: the Knicks live, every league asked recorded."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def __call__(self, league: str) -> bytes:
        from tests.sports_fixtures import body, derive, load

        self.calls.append(league)
        return body(derive(load("nba_post"), "401910111", state="in", period=2, short_detail="5:00 - 2nd",
                           scores=("55", "60")))


async def test_saving_a_built_in_team_wakes_the_sports_poller_and_the_board_then_shows_the_game(
        aiohttp_client, tmp_path, monkeypatch):
    import asyncio
    from datetime import datetime, timezone

    from director.__main__ import build_services
    from director.activities.select import Selected
    from director.clock import SystemClock
    from tests.fakes import settle

    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    fetch, cfg = _SportsScript(), _cfg(tmp_path)
    services = build_services(cfg, _boot(cfg), SystemClock(), None, "1", environ={}, sports_fetch=fetch)
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    poller = asyncio.create_task(services.sports.run())
    await settle()
    assert fetch.calls == []  # no activity reads a built-in team yet: ESPN is never asked
    assert (await _put_activities(client, KNICKS_ACTIVITY)).status == 200
    await settle()
    assert fetch.calls == ["nba"]
    shown = services.card_kit.board.select(datetime.now(timezone.utc), {"score"})
    assert isinstance(shown, Selected) and shown.activity.entity == "sports.nba_18"
    assert (await _put_activities(client)).status == 200  # removing it stops the polling for good
    await settle()
    assert fetch.calls == ["nba"] and services.sports.entity("sports.nba_18") is None
    poller.cancel()
    await asyncio.gather(poller, return_exceptions=True)
    await services.close()


async def test_seeding_adds_the_weather_alerts_and_rain_activities_once_and_not_again(aiohttp_client, tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    fetch = _NwsScript(200, b"{}")
    services = _build_nws(_cfg(tmp_path), fetch)
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    await services.seed()
    saved = (await (await client.get("/api/settings")).json())["settings"]
    assert [a["entity"] for a in saved["activities"]] == ["nws.alerts", "weather.rain"]
    assert saved["weather_alerts_seeded"] is True and saved["rain_seeded"] is True
    assert fetch.calls == ["https://api.weather.gov/points/41.0041,-122.4014"]
    await _put_activities(client)  # the user deletes it
    await services.seed()
    assert (await (await client.get("/api/settings")).json())["settings"].get("activities") is None
    assert len(fetch.calls) == 1
    await services.close()


# ---- live location wiring ---------------------------------------------------------------

async def _put_location(client, location):
    import json

    current = await (await client.get("/api/settings")).json()
    body = {"settings_version": current["settings_version"], "settings": {**current["settings"],
                                                                         "location": location}}
    return await client.put("/api/settings", data=json.dumps(body), headers={"Content-Type": "application/json"})


async def test_saving_a_location_applies_live_to_the_alerts_the_sun_and_the_card_zone(
        aiohttp_client, tmp_path, monkeypatch):
    import asyncio
    from datetime import datetime, timezone

    from director.__main__ import build_services
    from tests.fakes import FakeClock, settle

    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    cfg, fetch = _cfg(tmp_path), _NwsScript()
    services = build_services(cfg, _boot(cfg), FakeClock(datetime(2026, 12, 14, 18, 0, tzinfo=timezone.utc)), None, "1",
                              environ={}, nws_fetch=fetch)
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    poller = asyncio.create_task(services.alerts.run())
    await settle()
    assert (await _put_activities(client, ALERT_ACTIVITY)).status == 200
    await settle()
    assert services.alerts.entity("nws.alerts") is not None
    assert services.runner.status()["sun"]["today"]["sunset"].tzinfo.key == "America/Los_Angeles"

    moved = {"lat": 41.2, "lon": -122.6, "tz": "America/Denver"}
    assert (await _put_location(client, moved)).status == 200
    assert services.alerts.entity("nws.alerts") is None  # the old place's alerts are gone before the next poll
    await settle()
    assert "point=41.2,-122.6" in fetch.calls[-1]
    assert services.runner.status()["sun"]["today"]["sunset"].tzinfo.key == "America/Denver"
    assert services.card_kit.renderer.with_clock(True) is not None  # previews rebuild for the new zone

    assert (await _put_location(client, None)).status == 200
    await settle()
    assert "point=41.0041,-122.4014" in fetch.calls[-1]
    assert services.runner.status()["sun"]["today"]["sunset"].tzinfo.key == "America/Los_Angeles"
    poller.cancel()
    await asyncio.gather(poller, return_exceptions=True)
    await services.close()


async def test_geocode_search_is_served_through_the_injected_fetch(aiohttp_client, tmp_path, monkeypatch):
    from director.__main__ import build_services
    from director.clock import SystemClock
    from director.http_get import Reply

    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    urls = []

    async def geocode(url):
        urls.append(url)
        return Reply(200, b'{"results": [{"name": "Springfield", "latitude": 41.1, "longitude": -122.5, '
                          b'"timezone": "America/Los_Angeles"}]}')

    cfg = _cfg(tmp_path)
    services = build_services(cfg, _boot(cfg), SystemClock(), None, "1", environ={}, geocode_fetch=geocode)
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    resp = await client.get("/api/geocode", params={"q": "Springfield"})
    assert resp.status == 200 and (await resp.json())["results"][0]["tz"] == "America/Los_Angeles"
    assert (await client.get("/api/ha-home")).status == 404  # no HA in the test config
    await services.close()


# ---- the built-in rain wiring -----------------------------------------------------------

class _RainScript:
    """A fake Open-Meteo fetch: a wet hour at the real clock's now, every call recorded."""

    def __init__(self) -> None:
        self.calls: list[tuple[float, float]] = []

    async def __call__(self, lat: float, lon: float):
        import json
        from datetime import datetime, timedelta, timezone

        from director.weather.fetch import WeatherReply

        self.calls.append((lat, lon))
        step = timedelta(minutes=15)
        now = datetime.now(timezone.utc)
        first = now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0) - step
        labels = [int((first + step * (i + 1)).timestamp()) for i in range(9)]
        return WeatherReply(200, json.dumps({"minutely_15": {"time": labels, "precipitation": [1.0] * 9}}).encode())


RAIN_ACTIVITY = {"id": None, "name": "Rain", "enabled": True, "entity": "weather.rain",
                 "template": {"type": "rain", "attribute": "forecast"}, "active_when": None}


def _build_rain(cfg, rain):
    from director.__main__ import build_services
    from director.clock import SystemClock

    return build_services(cfg, _boot(cfg), SystemClock(), None, "1", environ={}, rain_fetch=rain)


async def test_saving_a_rain_activity_wakes_the_poller_and_the_board_then_shows_the_built_in_rain(
        aiohttp_client, tmp_path, monkeypatch):
    import asyncio
    from datetime import datetime, timezone

    from director.activities.select import Selected
    from tests.fakes import settle

    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    rain = _RainScript()
    services = _build_rain(_cfg(tmp_path), rain)
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    poller = asyncio.create_task(services.rain.run())
    await settle()
    assert rain.calls == []  # no activity reads weather.rain yet
    assert (await _put_activities(client, RAIN_ACTIVITY)).status == 200
    await settle()
    assert len(rain.calls) == 1 and rain.calls[0] == pytest.approx((41.0041, -122.4014), abs=1e-4)
    shown = services.card_kit.board.select(datetime.now(timezone.utc), {"rain"})
    assert isinstance(shown, Selected) and shown.activity.entity == "weather.rain"
    poller.cancel()
    await asyncio.gather(poller, return_exceptions=True)
    await services.close()


# ---- weather rules wiring ---------------------------------------------------------------------------------

def _storm_rule(condition="alert", **trigger):
    return {"id": None, "name": "Storm", "enabled": True, "source_id": "camera",
            "trigger": {"type": "weather", "condition": condition, **trigger}, "active_hours": None}


async def _put_rules(client, *rules):
    import json

    current = await (await client.get("/api/settings")).json()
    body = {"settings_version": current["settings_version"], "settings": {**current["settings"],
                                                                         "rules": list(rules)}}
    return await client.put("/api/settings", data=json.dumps(body), headers={"Content-Type": "application/json"})


async def test_saving_a_weather_rule_makes_its_source_wanted_and_the_runner_hears_the_poller(
        aiohttp_client, tmp_path, monkeypatch):
    import asyncio

    from tests.fakes import settle

    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    fetch = _NwsScript()
    services = _build_nws(_cfg(tmp_path), fetch)
    heard = []
    services.runner.weather_changed = lambda: heard.append(1)  # the wiring looks the method up when it fires
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    poller = asyncio.create_task(services.alerts.run())
    await settle()
    assert fetch.calls == [] and services.runner.status()["weather"]["alerts"] == "waiting"
    assert (await _put_rules(client, _storm_rule("raining"))).status == 200
    await settle()
    assert fetch.calls == []  # a rain rule does not want the NWS
    assert (await _put_rules(client, _storm_rule("alert"))).status == 200
    await settle()
    assert len(fetch.alert_calls) == 1 and heard  # the poller's announce woke the runner
    assert services.runner.status()["weather"]["alerts"] == "ok"
    poller.cancel()
    await asyncio.gather(poller, return_exceptions=True)
    await services.close()


async def test_a_weather_rule_in_a_place_the_nws_does_not_cover_reports_it(aiohttp_client, tmp_path, monkeypatch):
    import asyncio

    from tests.fakes import settle

    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    fetch = _NwsScript(404, b"{}")
    services = _build_nws(_cfg(tmp_path), fetch)
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    poller = asyncio.create_task(services.alerts.run())
    await settle()
    assert (await _put_rules(client, _storm_rule("alert"))).status == 200
    await settle()
    assert fetch.alert_calls == [] and services.runner.status()["weather"]["alerts"] == "not_covered"
    poller.cancel()
    await asyncio.gather(poller, return_exceptions=True)
    await services.close()


async def test_a_weather_rule_reads_the_rain_the_poller_serves(aiohttp_client, tmp_path, monkeypatch):
    import asyncio

    from tests.fakes import settle

    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    rain = _RainScript()
    services = _build_rain(_cfg(tmp_path), rain)
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    poller = asyncio.create_task(services.rain.run())
    await settle()
    assert services.runner.status()["weather"]["rain"] == "waiting"
    assert (await _put_rules(client, _storm_rule("raining"))).status == 200
    await settle()
    assert len(rain.calls) == 1 and services.runner.status()["weather"]["rain"] == "ok"
    poller.cancel()
    await asyncio.gather(poller, return_exceptions=True)
    await services.close()


# ---- MediaRemote registration is the director's own business -------------------

def test_startup_turns_mediaremote_registration_on(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("AIRPLAY_MR_REGISTER", raising=False)
    monkeypatch.delenv("HOMEVIEW_CREDS", raising=False)
    monkeypatch.delenv("HOMEVIEW_CREDS_FILE", raising=False)
    path = tmp_path / "director.yaml"
    path.write_text(yaml.safe_dump(VALID))
    assert main(["--config", str(path)]) == 2  # stops at the missing credentials, not at the MR check
    err = capsys.readouterr().err
    assert "credentials" in err and "AIRPLAY_MR_REGISTER" not in err
    assert os.environ["AIRPLAY_MR_REGISTER"] == "1"


def test_explicit_mediaremote_off_is_still_a_hard_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "0")
    path = tmp_path / "director.yaml"
    path.write_text(yaml.safe_dump({k: v for k, v in VALID.items() if k != "device"}))  # wizard boot: no credentials needed
    assert main(["--config", str(path)]) == 2
    assert "AIRPLAY_MR_REGISTER=1 is required" in capsys.readouterr().err


# ---- --check-config catches what fails at runtime -------------------------------

needs_non_root = pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")


def _check(tmp_path, capsys, config_changes, host_ips=lambda: HOST_IPS):
    path = tmp_path / "director.yaml"
    path.write_text(yaml.safe_dump({**VALID, **config_changes}))
    code = main(["--config", str(path), "--check-config"], host_ips)
    return code, capsys.readouterr()


@needs_non_root
def test_check_config_rejects_an_unwritable_state_directory(tmp_path, capsys):
    code, out = _check(tmp_path, capsys, {"state_path": "/homeview-no-such-root/state.json"})
    assert code == 2
    assert "state_path" in out.err and "/homeview-no-such-root" in out.err and "use ./data for a source run" in out.err


@needs_non_root
def test_check_config_rejects_an_unwritable_hls_out_dir(tmp_path, capsys):
    code, out = _check(tmp_path, capsys, {"hls": {**VALID["hls"], "out_dir": "/homeview-no-such-root/hls"}})
    assert code == 2
    assert "hls.out_dir" in out.err and "/homeview-no-such-root/hls" in out.err and "use ./hls for a source run" in out.err


@pytest.mark.parametrize("section", ["hls", "api"])
def test_check_config_rejects_a_bind_ip_this_host_does_not_have(tmp_path, capsys, section):
    code, out = _check(tmp_path, capsys, {section: {**VALID[section], "bind_ip": "10.255.255.254"}},
                       host_ips=lambda: ["192.168.7.20", "10.1.2.3"])
    assert code == 2
    assert f"{section}.bind_ip" in out.err and "10.255.255.254" in out.err
    assert "192.168.7.20" in out.err and "10.1.2.3" in out.err
    assert "ipconfig getifaddr en0" in out.err and "hostname -I" in out.err


def test_check_config_accepts_a_loopback_bind_ip_on_any_host(tmp_path, capsys):
    code, out = _check(tmp_path, capsys, {"api": {**VALID["api"], "bind_ip": "127.0.0.1"}, "hls": {**VALID["hls"], "bind_ip": "127.0.0.1"}},
                       host_ips=lambda: [])
    assert code == 0 and "ok:" in out.out


def test_check_config_accepts_creatable_paths_and_a_host_address(tmp_path, capsys):
    changes = {"state_path": str(tmp_path / "new" / "data" / "state.json"),
               "hls": {**VALID["hls"], "out_dir": str(tmp_path / "new" / "hls")}}
    code, out = _check(tmp_path, capsys, changes)
    assert code == 0 and "ok:" in out.out
    assert not (tmp_path / "new").exists()  # checking creates nothing


def test_startup_creates_the_state_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    monkeypatch.delenv("HOMEVIEW_CREDS", raising=False)
    monkeypatch.delenv("HOMEVIEW_CREDS_FILE", raising=False)
    state = tmp_path / "data" / "state.json"
    path = tmp_path / "director.yaml"
    path.write_text(yaml.safe_dump({**VALID, "state_path": str(state)}))
    assert main(["--config", str(path)]) == 2  # still stops at the missing credentials
    assert state.parent.is_dir()


@needs_non_root
def test_check_config_reports_a_state_path_under_a_directory_it_cannot_enter(tmp_path, capsys):
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o000)
    try:
        code, out = _check(tmp_path, capsys, {"state_path": str(locked / "app" / "state.json")})
    finally:
        locked.chmod(0o700)
    assert code == 2
    assert "state_path" in out.err and str(locked) in out.err and "use ./data for a source run" in out.err
    assert "Traceback" not in out.err


# ---- event cards ------------------------------------------------------------------------------------


def _event_kit(tmp_path, monkeypatch, activities=(), record=None):
    from datetime import datetime, timezone
    from types import MappingProxyType, SimpleNamespace
    from unittest.mock import MagicMock

    from director.__main__ import build_card_kit
    from director.config import RetryConfig
    from director.ha import EntityData
    from director.rules import Card, CardSource
    from director.settings import EffectiveSettings
    from tests.card_scenes import TZ
    from tests.fakes import FakeClock
    from tests.test_header_alert import wire

    start = datetime(2026, 12, 14, 23, 0, tzinfo=timezone.utc)
    alerts = EntityData("1", MappingProxyType({"alerts": [wire()]}))

    class Source:
        def __init__(self, data):
            self.data = data

        def entity(self, entity_id):
            return self.data

        def add_listener(self, listener):
            return lambda: None

    party = CardSource(id="party", name="Party", kind="card", card=Card(
        title="Robin's birthday", layout="event", event={"type": "birthday", "name": "Robin"}))
    settings = MagicMock()
    settings.current.return_value = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=(party,), rules=(),
                                                      activities=activities)
    cfg = SimpleNamespace(location=SimpleNamespace(zone=TZ, tz=TZ.key), output_size=None,
                          state_path=str(tmp_path / "state.json"), map_tiles=None, logo_hosts=())
    playing = EntityData("playing", MappingProxyType({"title": "Blue in Green", "message": "Standup"}))
    monkeypatch.setattr("director.card.service.EventFeed", lambda *args: ("event feed", args[0]))
    kit = build_card_kit(cfg, Source(playing), FakeClock(start), settings, {}, MagicMock(), "test", record=record,
                         virtual={"now_playing": Source(playing), "nws": Source(alerts)})
    return kit, start


def _event_header_activity(kit, start):
    from unittest.mock import MagicMock

    key = kit.event.headed(MagicMock()).header_key(start)
    chosen = getattr(key, "chosen", None)
    return getattr(getattr(chosen, "activity", None), "id", None)


def test_the_card_kit_serves_an_event_source(tmp_path, monkeypatch):
    kit, _ = _event_kit(tmp_path, monkeypatch)
    assert kit.feed("party") == ("event feed", "party")
    assert kit.event.size == 1088


def test_an_event_cards_header_shows_weather_alerts_and_no_other_activity(tmp_path, monkeypatch):
    from director.activities.model import Activity

    music = Activity(id="music", name="Music", enabled=True, entity="now_playing.atv_den",
                     template={"type": "now_playing"})
    diary = Activity(id="diary", name="Diary", enabled=True, entity="agenda.today", template={"type": "calendar"})
    alerts = Activity(id="alerts", name="Weather alerts", enabled=True, entity="nws.alerts",
                      template={"type": "alert", "min_severity": "Moderate"})

    kit, start = _event_kit(tmp_path, monkeypatch, activities=(music, diary))
    assert _event_header_activity(kit, start) is None
    kit, start = _event_kit(tmp_path, monkeypatch, activities=(music, diary, alerts))
    assert _event_header_activity(kit, start) == "alerts"


async def test_each_event_feed_gets_its_own_recorded_one_thread_pool(tmp_path, monkeypatch):
    import threading

    recorded = []
    kit, _ = _event_kit(tmp_path, monkeypatch, record=lambda kind, secs: recorded.append(kind))
    first, second = kit.event.frame_pool(), kit.event.frame_pool()
    try:
        threads = [await first.run("event", threading.get_ident) for _ in range(3)]
        assert first.executor is not second.executor
        assert len(set(threads)) == 1 and threads[0] != threading.get_ident()
        assert recorded == ["event"] * 3
    finally:
        first.executor.shutdown()
        second.executor.shutdown()


async def test_a_briefing_card_and_a_followed_team_fetch_todays_games_by_date(aiohttp_client, tmp_path, monkeypatch):
    import asyncio
    import json
    from datetime import datetime, timezone

    from director.__main__ import build_services
    from tests.fakes import FakeClock, settle

    monkeypatch.setenv("AIRPLAY_MR_REGISTER", "1")
    asked: list = []

    async def dated(league, day):
        asked.append((league, day.isoformat()))
        return json.dumps({"events": []}).encode()

    cfg, clock = _cfg(tmp_path), FakeClock(datetime(2027, 3, 1, 18, 0, tzinfo=timezone.utc))
    services = build_services(cfg, _boot(cfg), clock, None, "1", environ={}, sports_fetch=_SportsScript(),
                              sports_day_fetch=dated)
    client = await aiohttp_client(services.api_app, headers=OWN_HOST)
    poller = asyncio.create_task(services.today_games.run())
    assert (await _put_activities(client, KNICKS_ACTIVITY)).status == 200
    await settle()
    assert asked == []  # no briefing card yet

    sources = (await (await client.get("/api/settings")).json())["settings"]["sources"]
    assert (await _put_settings(client, sources=[*sources, BRIEFING_SOURCE])).status == 200
    await settle()

    assert asked == [("nba", "2027-03-01"), ("nba", "2027-03-02")]  # a Pacific day spans two Eastern ones
    poller.cancel()
    await asyncio.gather(poller, return_exceptions=True)
    await services.close()
