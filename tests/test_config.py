"""Config and credential loading."""

import logging
import re
from pathlib import Path

import pytest
import yaml

from director.config import ConfigError, load_config, load_credentials

SENTINEL = "SENTINEL-SECRET-7f3a9c"

VALID = {
    "device": {"ip": "192.168.1.50", "identifier": "AA:BB:CC:DD:EE:FF"},
    "hls": {"bind_ip": "192.168.1.10", "port": 8765, "out_dir": "/tmp/hls"},
    "api": {"bind_ip": "192.168.1.10", "port": 8780},
    "source_url": "https://cam.example.com/camera/index.m3u8",
    "location": {"lat": 41.004081, "lon": -122.4014, "tz": "America/Los_Angeles"},
    "state_path": "/tmp/state.json",
}


def write(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "director.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


def with_change(section: str, key: str | None, value) -> dict:
    data = {k: (dict(v) if isinstance(v, dict) else v) for k, v in VALID.items()}
    if key is None:
        data[section] = value
    elif value is _DELETE:
        del data[section][key]
    else:
        data[section][key] = value
    return data


_DELETE = object()


def test_valid_config_loads_with_defaults(tmp_path):
    cfg = load_config(write(tmp_path, VALID))
    assert cfg.device.ip == "192.168.1.50"
    assert cfg.window.before_min == 45 and cfg.window.after_min == 15
    assert cfg.retry.count == 3 and cfg.retry.delays_s == (15, 60, 180)


def test_config_without_a_camera_loads(tmp_path):
    data = {k: v for k, v in VALID.items() if k != "source_url"}
    assert load_config(write(tmp_path, data)).source_url is None


def test_config_is_frozen(tmp_path):
    cfg = load_config(write(tmp_path, VALID))
    with pytest.raises(Exception):
        cfg.device.ip = "1.2.3.4"


@pytest.mark.parametrize(
    "data, field",
    [
        (with_change("device", "ip", _DELETE), "device.ip"),
        (with_change("location", "tz", "Mars/Valles_Marineris"), "location.tz"),
        (with_change("retry", None, {"count": -1}), "retry.count"),
        (with_change("hls", "port", 70000), "hls.port"),
        (with_change("api", "port", 0), "api.port"),
        (with_change("hls", "bind_ip", "0.0.0.0"), "hls.bind_ip"),
    ],
)
def test_invalid_field_raises_config_error_naming_it(tmp_path, data, field):
    with pytest.raises(ConfigError) as err:
        load_config(write(tmp_path, data))
    assert field in str(err.value)


def test_missing_or_unparseable_file_raises_config_error(tmp_path):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "nope.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("device: [unclosed")
    with pytest.raises(ConfigError):
        load_config(bad)


def test_credentials_load_trimmed_from_file(tmp_path):
    creds_file = tmp_path / "creds"
    creds_file.write_text(f"  {SENTINEL}\n")
    creds = load_credentials(environ={"HOMEVIEW_CREDS_FILE": str(creds_file)})
    assert creds.reveal() == SENTINEL


def test_credentials_load_from_env_var():
    creds = load_credentials(environ={"HOMEVIEW_CREDS": SENTINEL})
    assert creds.reveal() == SENTINEL


@pytest.mark.parametrize("environ", [{}, {"HOMEVIEW_CREDS": "   "}])
def test_missing_credentials_raise(environ):
    with pytest.raises(ConfigError):
        load_credentials(environ=environ)


def test_unreadable_credentials_file_raises_without_secret(tmp_path):
    with pytest.raises(ConfigError) as err:
        load_credentials(environ={"HOMEVIEW_CREDS_FILE": str(tmp_path / "missing")})
    assert SENTINEL not in str(err.value)


def test_credentials_repr_and_str_never_contain_secret():
    creds = load_credentials(environ={"HOMEVIEW_CREDS": SENTINEL})
    assert SENTINEL not in repr(creds)
    assert SENTINEL not in str(creds)
    assert SENTINEL not in f"{creds!r} {creds}"


@pytest.mark.parametrize("section", ["api", "hls"])
@pytest.mark.parametrize(
    "ip", ["0.0.0.0", "::", "8.8.8.8", "169.254.10.1", "100.64.0.1", "2001:db8::1", "fe80::1"]
)
def test_bind_ip_must_not_be_wildcard_or_public(tmp_path, section, ip):
    with pytest.raises(ConfigError) as err:
        load_config(write(tmp_path, with_change(section, "bind_ip", ip)))
    assert f"{section}.bind_ip" in str(err.value)


@pytest.mark.parametrize("section", ["api", "hls"])
@pytest.mark.parametrize(
    "ip", ["192.168.1.10", "172.16.5.4", "172.31.255.1", "192.168.1.2", "fd12:3456::1", "127.0.0.1", "::1"]
)
def test_bind_ip_accepts_private_and_loopback(tmp_path, section, ip):
    cfg = load_config(write(tmp_path, with_change(section, "bind_ip", ip)))
    assert getattr(cfg, section).bind_ip == ip


CROP = {"x": 1680, "y": 0, "w": 2160, "h": 2160}
OUT = {"w": 1088, "h": 1088}


def test_crop_is_optional_and_defaults_off(tmp_path):
    cfg = load_config(write(tmp_path, VALID))
    assert cfg.crop is None and cfg.output_size is None


def test_crop_with_output_size_loads(tmp_path):
    cfg = load_config(write(tmp_path, {**VALID, "crop": CROP, "output_size": OUT}))
    assert (cfg.crop.x, cfg.crop.y, cfg.crop.w, cfg.crop.h) == (1680, 0, 2160, 2160)
    assert (cfg.output_size.w, cfg.output_size.h) == (1088, 1088)


@pytest.mark.parametrize(
    "extra, field",
    [
        ({"crop": {**CROP, "w": 2161}, "output_size": OUT}, "crop.w"),
        ({"crop": {**CROP, "x": 1681}, "output_size": OUT}, "crop.x"),
        ({"crop": {**CROP, "y": -2}, "output_size": OUT}, "crop.y"),
        ({"crop": {**CROP, "h": 0}, "output_size": OUT}, "crop.h"),
        ({"crop": {**CROP, "w": 12.5}, "output_size": OUT}, "crop.w"),
        ({"crop": CROP, "output_size": {"w": 1087, "h": 1088}}, "output_size.w"),
        ({"crop": CROP, "output_size": {"w": 1088, "h": 0}}, "output_size.h"),
        ({"crop": CROP}, "output_size"),
        ({"output_size": OUT}, "crop"),
    ],
)
def test_invalid_crop_or_output_size_names_field(tmp_path, extra, field):
    with pytest.raises(ConfigError) as err:
        load_config(write(tmp_path, {**VALID, **extra}))
    assert field in str(err.value)


def test_example_config_is_valid_and_generic():
    from pathlib import Path

    path = Path(__file__).parent.parent / "config" / "director.example.yaml"
    cfg = load_config(path)
    # A new install comes up unmanaged so the setup wizard can pair it.
    assert cfg.device is None and cfg.hls.bind_ip is None
    assert cfg.state_path.startswith("/data/")
    text = path.read_text()
    assert "# client_name: HomeStage" in text
    assert not re.search(r"\b10\.\d+\.\d+\.\d+", text)  # only generic example addresses


SERVICE = {
    "name": "Living Room",
    "identifier": "AA:BB:CC:DD:EE:FF",
    "port": 7000,
    "properties": {"deviceid": "AA:BB:CC:DD:EE:FF", "features": "0x4A7FDE55,0x3C177BDE", "acl": "0"},
}


def with_service(service) -> dict:
    return {**VALID, "device": {**VALID["device"], "airplay_service": service}}


def test_airplay_service_is_optional(tmp_path):
    assert load_config(write(tmp_path, VALID)).device.airplay_service is None


def test_airplay_service_loads(tmp_path):
    svc = load_config(write(tmp_path, with_service(SERVICE))).device.airplay_service
    assert (svc.identifier, svc.port, svc.name) == ("AA:BB:CC:DD:EE:FF", 7000, "Living Room")
    assert svc.properties["acl"] == "0"


@pytest.mark.parametrize(
    "service, field",
    [
        ({k: v for k, v in SERVICE.items() if k != "identifier"}, "device.airplay_service.identifier"),
        ({**SERVICE, "identifier": ""}, "device.airplay_service.identifier"),
        ({**SERVICE, "port": "7000"}, "device.airplay_service.port"),
        ({**SERVICE, "port": 70000}, "device.airplay_service.port"),
        ({**SERVICE, "properties": {"acl": 0}}, "device.airplay_service.properties"),
        ({**SERVICE, "properties": ["acl"]}, "device.airplay_service.properties"),
    ],
)
def test_invalid_airplay_service_names_field(tmp_path, service, field):
    with pytest.raises(ConfigError) as err:
        load_config(write(tmp_path, with_service(service)))
    assert field in str(err.value)


def test_airplay_service_identifier_must_match_device_identifier(tmp_path):
    data = with_service({**SERVICE, "identifier": "11:22:33:44:55:66"})
    with pytest.raises(ConfigError) as err:
        load_config(write(tmp_path, data))
    assert "identifier" in str(err.value)


def test_captured_airplay_service_record_is_a_valid_service(tmp_path):
    from pathlib import Path

    root = Path(__file__).parent.parent
    record = yaml.safe_load((root / "docs" / "homeview-airplay-service.yaml").read_text())["airplay_service"]
    cfg = load_config(write(tmp_path, {**VALID, "device": {**VALID["device"], "identifier": record["identifier"], "airplay_service": record}}))
    svc = cfg.device.airplay_service
    assert (svc.identifier, svc.port, svc.name) == (record["identifier"], record["port"], record["name"])
    assert svc.properties == record["properties"]



def test_ffmpeg_threads_defaults_to_two_and_rejects_less_than_one(tmp_path):
    assert load_config(write(tmp_path, VALID)).ffmpeg_threads == 2
    assert load_config(write(tmp_path, {**VALID, "ffmpeg_threads": 4})).ffmpeg_threads == 4
    with pytest.raises(ConfigError, match="ffmpeg_threads"):
        load_config(write(tmp_path, {**VALID, "ffmpeg_threads": 0}))


def test_allowed_hosts_default_to_the_api_address_and_loopback_only():
    from director.config import Config

    cfg = Config.model_validate({**VALID, "api": {"bind_ip": "192.168.1.10", "port": 8780}})
    assert cfg.allowed_hosts is None
    assert set(cfg.resolved_allowed_hosts) == {
        "192.168.1.10:8780", "localhost:8780", "127.0.0.1:8780"}


def test_client_name_defaults_to_homestage_and_cannot_be_blank():
    from director.config import Config

    assert Config.model_validate(VALID).device.client_name == "HomeStage"
    named = Config.model_validate({**VALID, "device": {**VALID["device"], "client_name": "Stage"}})
    assert named.device.client_name == "Stage"
    with pytest.raises(ValueError, match="client_name"):
        Config.model_validate({**VALID, "device": {**VALID["device"], "client_name": "  "}})


def test_allowed_hosts_can_be_set_and_are_validated():
    from director.config import Config

    cfg = Config.model_validate({**VALID, "allowed_hosts": ["Home.Example", "198.51.100.1:80"]})
    assert cfg.resolved_allowed_hosts == ["home.example", "198.51.100.1:80"]
    for bad in ([], [""], ["https://x"], ["a/b"], ["a b"]):
        with pytest.raises(Exception):
            Config.model_validate({**VALID, "allowed_hosts": bad})


def test_ipv6_api_address_is_bracketed_in_the_default_hosts():
    from director.config import Config

    cfg = Config.model_validate({**VALID, "api": {"bind_ip": "::1", "port": 8780}})
    assert "[::1]:8780" in cfg.resolved_allowed_hosts


# ---- Home Assistant (v3) ------------------------------------------------------------------------


def test_ha_is_optional():
    from director.config import Config

    assert Config.model_validate(VALID).ha is None


@pytest.mark.parametrize(
    ("url", "ws_url"),
    [
        ("http://192.168.1.20:8123", "ws://192.168.1.20:8123/api/websocket"),
        ("https://ha.example.com/", "wss://ha.example.com/api/websocket"),
        ("http://ha.lan:8123/proxy", "ws://ha.lan:8123/proxy/api/websocket"),
    ],
)
def test_ha_url_maps_to_the_websocket_endpoint(url, ws_url):
    from director.config import Config

    cfg = Config.model_validate({**VALID, "ha": {"url": url, "token_env": "HA_TOKEN"}})
    assert cfg.ha.ws_url == ws_url and cfg.ha.token_env == "HA_TOKEN"


def test_ha_token_env_has_a_default():
    from director.config import Config

    assert Config.model_validate({**VALID, "ha": {"url": "http://ha.lan:8123"}}).ha.token_env == "HOMEVIEW_HA_TOKEN"


@pytest.mark.parametrize(
    "ha",
    [
        {"url": "ws://ha.lan:8123"},
        {"url": "ftp://ha.lan"},
        {"url": "http://"},
        {"url": "http://ha.lan?x=1"},
        {"url": "http://u:p@ha.lan"},
        {"url": "http://ha.lan", "token_env": "lower-case"},
        {"url": "http://ha.lan", "token": "inline-secrets-are-not-accepted"},
    ],
)
def test_bad_ha_config_is_rejected_naming_the_field(tmp_path, ha):
    with pytest.raises(ConfigError) as exc:
        load_config(write(tmp_path, {**VALID, "ha": ha}))
    assert "ha" in str(exc.value)


@pytest.mark.parametrize("name", ["a\nb", "a\rb", "a\x00b", "tab\there", "del\x7f", "x" * 65, ""])
def test_client_name_rejects_control_chars_and_bad_length(name):
    from director.config import Config

    with pytest.raises(ValueError, match="client_name"):
        Config.model_validate({**VALID, "device": {**VALID["device"], "client_name": name}})


def test_client_name_accepts_up_to_64_printable_chars():
    from director.config import Config

    name = "Hôme Vièw " + "x" * 54
    assert len(name) == 64
    assert Config.model_validate({**VALID, "device": {**VALID["device"], "client_name": name}}).device.client_name == name


# ---- setup wizard: the receiver may be set up in the web UI instead ---------------


def test_config_without_device_or_hls_bind_ip_loads(tmp_path):
    data = {**VALID, "hls": {"port": 8765, "out_dir": "/tmp/hls"}}
    del data["device"]
    cfg = load_config(write(tmp_path, data))
    assert cfg.device is None
    assert cfg.hls.bind_ip is None


def test_hls_base_url_is_built_for_any_bind_ip():
    from director.config import HlsConfig

    hls = HlsConfig(port=8765)
    assert hls.url_for("192.168.1.10") == "http://192.168.1.10:8765"
    assert hls.url_for("fd00::5") == "http://[fd00::5]:8765"


def test_a_config_without_the_deprecated_seamless_switch_loads_silently(tmp_path, caplog):
    with caplog.at_level(logging.INFO, logger="director.config"):
        load_config(write(tmp_path, VALID))
    assert caplog.records == []


def test_the_deprecated_seamless_switch_true_still_loads_with_one_deprecation_note(tmp_path, caplog):
    with caplog.at_level(logging.INFO, logger="director.config"):
        cfg = load_config(write(tmp_path, with_change("hls", "seamless_switch", True)))
    assert cfg.hls.port == 8765
    assert [(r.levelno, "deprecated" in r.getMessage()) for r in caplog.records] == [(logging.INFO, True)]


def test_the_deprecated_seamless_switch_false_loads_and_warns_that_it_is_ignored(tmp_path, caplog):
    with caplog.at_level(logging.INFO, logger="director.config"):
        load_config(write(tmp_path, with_change("hls", "seamless_switch", False)))
    assert [(r.levelno, "ignored" in r.getMessage()) for r in caplog.records] == [(logging.WARNING, True)]


def test_hls_still_rejects_unknown_keys(tmp_path):
    with pytest.raises(ConfigError) as err:
        load_config(write(tmp_path, with_change("hls", "seamless_switching", True)))
    assert "hls.seamless_switching" in str(err.value)


def test_logo_hosts_default_to_espns_cdn_and_can_be_listed_in_any_case(tmp_path):
    assert load_config(write(tmp_path, VALID)).logo_hosts == ("a.espncdn.com",)
    cfg = load_config(write(tmp_path, with_change("logo_hosts", None, ["Logos.Example.com", "a.espncdn.com"])))
    assert cfg.logo_hosts == ("logos.example.com", "a.espncdn.com")


@pytest.mark.parametrize("host", ["https://a.espncdn.com", "a.espncdn.com:443", "a.espncdn.com/x", "localhost",
                                  "-bad.example.com", "a b.example.com", ""])
def test_a_logo_host_must_be_a_bare_dotted_host_name(tmp_path, host):
    with pytest.raises(ConfigError, match="logo_hosts"):
        load_config(write(tmp_path, {**VALID, "logo_hosts": [host]}))


def _config_models() -> list[type]:
    import director.config as config_module
    from pydantic import BaseModel

    return [
        obj
        for obj in vars(config_module).values()
        if isinstance(obj, type) and issubclass(obj, BaseModel) and obj.__module__ == config_module.__name__
    ]


def test_every_config_field_has_a_description():
    """The docs site's generated schema table reads these, so none may be blank."""
    from director.config import Config

    assert Config.model_fields["device"].description
    blank = [
        f"{model.__name__}.{name}"
        for model in _config_models()
        for name, field in model.model_fields.items()
        if not field.description
    ]
    assert blank == []
