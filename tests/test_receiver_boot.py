"""Which receiver the director boots with: env/YAML (managed) over the wizard's data dir."""

import pytest

from director.config import Config, ConfigError, Credentials
from director.receiver_runtime import resolve_receiver
from director.receiver_store import save
from tests.test_config import VALID
from tests.test_receiver_store import RECORD

SENTINEL = "SENTINEL-SECRET-7f3a9c"


def _cfg(device: bool = True, bind_ip: str | None = "192.168.1.10") -> Config:
    data = {**VALID, "hls": {**VALID["hls"], "bind_ip": bind_ip}}
    if not device:
        del data["device"]
    return Config.model_validate(data)


@pytest.fixture
def creds_file(tmp_path):
    path = tmp_path / "creds"
    path.write_text(SENTINEL)
    return str(path)


@pytest.mark.parametrize("env_kind", ["file", "string"])
def test_env_creds_plus_yaml_device_is_managed(tmp_path, creds_file, env_kind):
    environ = {"HOMEVIEW_CREDS_FILE": creds_file} if env_kind == "file" else {"HOMEVIEW_CREDS": SENTINEL}
    save(tmp_path / "data", RECORD, Credentials("WIZARD-CREDS"))  # ignored: config wins
    boot = resolve_receiver(_cfg(), environ, tmp_path / "data")
    assert boot.managed
    assert boot.runtime.device.ip == VALID["device"]["ip"]
    assert boot.runtime.credentials.reveal() == SENTINEL
    assert boot.runtime.bind_ip == "192.168.1.10"


def test_env_creds_without_yaml_device_is_a_config_error(tmp_path):
    with pytest.raises(ConfigError, match="device"):
        resolve_receiver(_cfg(device=False), {"HOMEVIEW_CREDS": SENTINEL}, tmp_path)


def test_yaml_device_without_env_creds_is_a_config_error(tmp_path):
    with pytest.raises(ConfigError, match="credentials"):
        resolve_receiver(_cfg(), {}, tmp_path)


def test_managed_needs_hls_bind_ip(tmp_path):
    with pytest.raises(ConfigError, match="hls.bind_ip"):
        resolve_receiver(_cfg(bind_ip=None), {"HOMEVIEW_CREDS": SENTINEL}, tmp_path)


def test_data_dir_only_is_unmanaged_and_configured(tmp_path):
    save(tmp_path, RECORD, Credentials(SENTINEL))
    boot = resolve_receiver(_cfg(device=False, bind_ip=None), {}, tmp_path)
    assert not boot.managed
    runtime = boot.runtime
    assert runtime.credentials.reveal() == SENTINEL
    assert runtime.device.ip == RECORD.ip
    assert runtime.device.airplay_service == RECORD.airplay_service
    assert runtime.device.identifier == RECORD.airplay_service.identifier
    assert runtime.device.client_name == RECORD.client_name
    assert runtime.bind_ip == RECORD.bind_ip
    assert runtime.name == RECORD.name


def test_nothing_set_up_is_unmanaged_without_a_runtime(tmp_path):
    boot = resolve_receiver(_cfg(device=False, bind_ip=None), {}, tmp_path)
    assert not boot.managed and boot.runtime is None


def test_yaml_bind_ip_overrides_the_records(tmp_path):
    save(tmp_path, RECORD, Credentials(SENTINEL))
    boot = resolve_receiver(_cfg(device=False, bind_ip="10.1.2.3"), {}, tmp_path)
    assert not boot.managed and boot.runtime.bind_ip == "10.1.2.3"


def test_runtime_repr_never_shows_the_credentials(tmp_path):
    save(tmp_path, RECORD, Credentials(SENTINEL))
    boot = resolve_receiver(_cfg(device=False, bind_ip=None), {}, tmp_path)
    assert SENTINEL not in repr(boot) and SENTINEL not in str(boot.runtime)
