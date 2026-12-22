"""`setup init` through the CLI: what it writes, what it refuses to overwrite, and `.env` handling."""

from __future__ import annotations

import stat
from collections.abc import Callable
from pathlib import Path

import pytest

from director.config import load_config
from director.interfaces import Address

ADDRESSES = (Address("192.168.1.10", 24, "eth0"),)
TOKEN = "llat-very-secret-token"


@pytest.fixture
def init(setup_cli, make_deps):
    async def run(*extra: str, target: str = "docker", bind_ip: str = "192.168.1.10", tz: str = "Europe/London"):
        deps = make_deps(host_addresses=lambda: ADDRESSES)
        return await setup_cli("init", "--json", "--target", target, "--bind-ip", bind_ip, "--lat", "51.5",
                               "--lon=-0.12", "--tz", tz, *extra, deps=deps)

    return run


def _mode(path: str) -> int:
    return stat.S_IMODE(Path(path).stat().st_mode)


async def test_docker_writes_a_loadable_config_and_a_private_env_file(init):
    run = await init("--ha-url", "http://192.168.1.20:8123")

    assert run.code == 0 and run.json["data"]["changed"] is True
    cfg = load_config("config/director.yaml")
    assert (cfg.api.bind_ip, cfg.hls.bind_ip) == ("192.168.1.10", "192.168.1.10")
    assert (cfg.state_path, cfg.hls.out_dir) == ("/data/state.json", "/hls")
    assert cfg.ha.url == "http://192.168.1.20:8123"
    assert Path(".env").read_text() == "HOMEVIEW_HA_TOKEN=\n"
    assert _mode(".env") == 0o600
    # The container runs as another user and reads the config through a bind mount.
    assert _mode("config/director.yaml") & stat.S_IROTH


async def test_macos_defaults_to_absolute_paths_in_the_checkout(init, tmp_path):
    assert (await init(target="macos")).code == 0

    cfg = load_config("config/director.yaml")
    assert cfg.state_path == str(tmp_path / "data" / "state.json")
    assert cfg.hls.out_dir == str(tmp_path / "hls")
    assert cfg.ha is None


async def test_path_flags_override_the_defaults(init):
    assert (await init("--state-path", "/srv/s.json", "--hls-dir", "/srv/hls")).code == 0

    cfg = load_config("config/director.yaml")
    assert (cfg.state_path, cfg.hls.out_dir) == ("/srv/s.json", "/srv/hls")


async def test_running_again_changes_nothing(init):
    await init()
    before = Path("config/director.yaml").read_bytes()

    run = await init()

    assert run.code == 0 and run.json["data"]["changed"] is False
    assert Path("config/director.yaml").read_bytes() == before


async def test_a_different_config_is_refused_and_left_byte_identical(init):
    Path("config").mkdir()
    Path("config/director.yaml").write_bytes(b"# mine\r\nkeep: true\n")

    run = await init()

    assert run.code == 2 and run.json["error"]["code"] == "config_exists"
    assert "--force" in run.json["error"]["fix"]
    assert Path("config/director.yaml").read_bytes() == b"# mine\r\nkeep: true\n"
    assert not Path(".env").exists()


async def test_force_backs_the_old_config_up_and_never_over_an_earlier_backup(init):
    Path("config").mkdir()
    Path("config/director.yaml").write_bytes(b"# first\r\n")
    first = await init("--force")
    Path("config/director.yaml").write_bytes(b"# second\n")

    second = await init("--force")  # the fake clock has not moved

    assert first.code == second.code == 0
    assert Path(first.json["data"]["backup"]).read_bytes() == b"# first\r\n"
    assert Path(second.json["data"]["backup"]).read_bytes() == b"# second\n"
    assert load_config("config/director.yaml").api.bind_ip == "192.168.1.10"


async def test_an_existing_token_survives_even_with_force_and_is_not_printed(init):
    Path(".env").write_text(f"HOMEVIEW_HA_TOKEN={TOKEN}\n")

    run = await init("--force")

    assert run.code == 0
    assert Path(".env").read_text() == f"HOMEVIEW_HA_TOKEN={TOKEN}\n"
    assert TOKEN not in run.out + run.err


async def test_a_symlinked_env_file_is_written_through(init):
    Path("shared.env").write_text("OTHER=1\n")
    Path(".env").symlink_to("shared.env")

    assert (await init()).code == 0

    assert Path(".env").is_symlink()
    assert Path("shared.env").read_text() == "OTHER=1\nHOMEVIEW_HA_TOKEN=\n"


@pytest.mark.parametrize("bind_ip", ["0.0.0.0", "8.8.8.8", "127.0.0.1", "192.168.1.99", "nonsense"])
async def test_an_address_this_host_cannot_serve_the_lan_from_is_refused(init, bind_ip):
    run = await init(bind_ip=bind_ip)

    assert run.code == 2 and run.json["error"]["code"] == "bad_bind_ip"
    assert not Path("config").exists() and not Path(".env").exists()


@pytest.mark.parametrize("flags", [{"tz": "Mars/Olympus"}, {}], ids=["timezone", "ha-url"])
async def test_an_invalid_value_writes_nothing(init, flags):
    extra = () if flags else ("--ha-url", "http://user:hunter2secret@ha.local")

    run = await init(*extra, **flags)

    assert run.code == 2 and run.json["error"]["code"] == "invalid_value"
    assert "hunter2secret" not in run.out + run.err
    assert not Path("config").exists()


async def test_a_config_path_that_is_a_directory_is_reported(init):
    Path("config/director.yaml").mkdir(parents=True)  # what `compose up` leaves when the file was missing

    run = await init("--force")

    assert run.code == 2 and run.json["error"]["code"] == "cannot_write"


@pytest.mark.parametrize("alias", [
    lambda shared: shared,
    lambda shared: f"config/../{shared}",
    lambda shared: _linked(shared, Path.symlink_to),
    lambda shared: _linked(shared, Path.hardlink_to),
], ids=["same path", "another spelling", "symlink", "hardlink"])
async def test_config_and_env_file_naming_one_file_is_refused_before_any_write(init, alias):
    Path("config").mkdir()
    Path(".env").write_text(f"HOMEVIEW_HA_TOKEN={TOKEN}\n")

    run = await init("--config", alias(".env"), "--env-file", ".env", "--force")

    assert run.code == 2 and run.json["error"]["code"] == "same_file" and run.json["error"]["fix"]
    assert Path(".env").read_text() == f"HOMEVIEW_HA_TOKEN={TOKEN}\n"
    assert not list(Path().glob("**/*.bak-*"))


async def test_one_new_file_for_both_is_refused_and_not_created(init):
    run = await init("--config", "new", "--env-file", "./new")

    assert run.code == 2 and run.json["error"]["code"] == "same_file"
    assert not Path("new").exists()


def _linked(target: str, link: Callable[[Path, Path], None]) -> str:
    link(Path("alias"), Path(target).resolve())
    return "alias"
