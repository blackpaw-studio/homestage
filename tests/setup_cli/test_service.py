"""`setup service install|uninstall`, with launchctl faked: no test touches the real launchd."""

from __future__ import annotations

import os
import plistlib
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from director.interfaces import Address
from director.setup_cli.commands import service
from director.setup_cli.deps import ProcessResult
from tests.fakes import FakeClock
from tests.test_config import VALID

TOKEN = "SENTINEL-TOKEN-eyJhbGciOiJIUzI1NiJ9"
LABEL = "studio.blackpaw.homestage"
DOMAIN = f"gui/{os.getuid()}"
TARGET = f"{DOMAIN}/{LABEL}"


class InstantClock(FakeClock):
    """Sleeping moves time on at once."""

    async def sleep(self, seconds: float) -> None:
        self._mono += seconds


class FakeLaunchd:
    """`launchctl` as launchd answers it: what is loaded, and every call made."""

    def __init__(self) -> None:
        self.gui = True
        self.loaded = False
        self.unload_polls = 0  # `print` calls that still see the job after bootout
        self.bootstrap_failures = 0
        self.bootout_fails = False
        self.calls: list[list[str]] = []
        self._leaving = 0

    async def __call__(self, argv):
        assert argv[0] == "launchctl"
        self.calls.append(list(argv[1:]))
        verb, args = argv[1], list(argv[2:])
        if verb == "print" and args == [DOMAIN]:
            return ProcessResult(0 if self.gui else 125, "", "")
        if verb == "print":
            if self._leaving:
                self._leaving -= 1
                return ProcessResult(0, "", "")
            return ProcessResult(0 if self.loaded else 113, "", "")
        if verb == "bootout":
            if self.bootout_fails:
                return ProcessResult(5, "", "Boot-out failed: 5: Input/output error")
            self.loaded, self._leaving = False, self.unload_polls
        if verb == "bootstrap":
            assert not self._leaving, "bootstrapped before the old job had gone"
            if self.bootstrap_failures:
                self.bootstrap_failures -= 1
                return ProcessResult(5, "", "Bootstrap failed: 5: Input/output error")
            self.loaded = True
        return ProcessResult(0, "", "")

    def verbs(self) -> list[str]:
        return [call[0] for call in self.calls if call[0] != "print"]


@pytest.fixture
def checkout(tmp_path):
    """A source checkout that has everything the service needs, plus a fake Homebrew-style ffmpeg."""
    root = tmp_path / "Home Stage"  # a space: nothing may depend on shell quoting
    for relative in (".venv/bin/python", "web/dist/index.html", "brew/ffmpeg"):
        file = root / relative
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("")
        file.chmod(0o755)
    template = Path(__file__).resolve().parents[2] / service.TEMPLATE
    (root / service.TEMPLATE).parent.mkdir(parents=True)
    (root / service.TEMPLATE).write_bytes(template.read_bytes())
    config = {**VALID, "state_path": str(root / "data/state.json"),
              "hls": {**VALID["hls"], "out_dir": str(root / "hls")}}
    (root / "config").mkdir()
    (root / "config/director.yaml").write_text(yaml.safe_dump(config))
    (root / ".env").write_text(f"HOMEVIEW_HA_TOKEN={TOKEN}\n")
    return root


@pytest.fixture(autouse=True)
def _no_system_ffmpeg(monkeypatch):
    monkeypatch.setattr(service, "FFMPEG_FALLBACK_DIRS", ())


@pytest.fixture
def launchd():
    return FakeLaunchd()


@pytest.fixture
def run_service(setup_cli, make_deps, checkout, launchd, tmp_path, monkeypatch):
    monkeypatch.chdir(checkout)

    async def run(action: str, **overrides):
        fields = {
            "platform": "darwin",
            "repo_root": checkout,
            "environ": {"HOME": str(tmp_path / "home"), "PATH": str(checkout / "brew")},
            "run_process": launchd,
            "host_addresses": lambda: [Address(VALID["hls"]["bind_ip"], 24, "en0")],
            "clock": InstantClock(datetime(2026, 1, 1, tzinfo=timezone.utc)),
        }
        return await setup_cli("service", action, "--json", deps=make_deps(**{**fields, **overrides}))

    return run


@pytest.fixture
def plist_path(tmp_path):
    return tmp_path / "home/Library/LaunchAgents" / f"{LABEL}.plist"


async def test_install_writes_an_agent_with_absolute_paths_and_no_secret(run_service, plist_path, checkout,
                                                                       launchd, tmp_path):
    result = await run_service("install")

    assert result.code == 0, result.out
    raw = plist_path.read_bytes()
    assert TOKEN.encode() not in raw
    agent = plistlib.loads(raw)
    assert agent["ProgramArguments"] == [
        str(checkout / ".venv/bin/python"), "-m", "director",
        "--config", str(checkout / "config/director.yaml"),
        "--env-file", str(checkout / ".env"),
        "--web-root", str(checkout / "web/dist"),
    ]
    assert agent["WorkingDirectory"] == str(checkout)
    assert agent["EnvironmentVariables"]["PATH"].split(":")[0] == str(checkout / "brew")
    assert (agent["Label"], agent["RunAtLoad"], agent["KeepAlive"]) == (LABEL, True, True)
    assert agent["ThrottleInterval"] > 0
    logs = tmp_path / "home/Library/Logs/HomeStage"
    assert logs.is_dir()
    assert Path(agent["StandardOutPath"]).parent == logs
    assert Path(agent["StandardErrorPath"]).parent == logs
    assert launchd.calls[-1] == ["bootstrap", DOMAIN, str(plist_path)]
    assert result.json["data"]["changed"] is True


async def test_reinstall_restarts_the_loaded_agent_and_changes_nothing(run_service, plist_path, launchd):
    await run_service("install")
    first = plist_path.read_bytes()
    launchd.calls.clear()
    launchd.unload_polls = 3  # bootout returns before the director has exited

    result = await run_service("install")

    assert result.code == 0, result.out
    assert (result.json["data"]["changed"], result.json["data"]["restarted"]) == (False, True)
    assert plist_path.read_bytes() == first
    assert launchd.verbs() == ["bootout", "enable", "bootstrap"]
    assert launchd.loaded


async def test_a_bootstrap_that_fails_at_first_is_retried(run_service, launchd):
    launchd.bootstrap_failures = 2

    assert (await run_service("install")).code == 0
    assert launchd.loaded


async def test_a_bootstrap_that_keeps_failing_is_reported(run_service, launchd):
    launchd.bootstrap_failures = 100

    result = await run_service("install")

    assert (result.code, result.json["error"]["code"]) == (2, "launchctl_failed")
    assert "Input/output error" in result.json["error"]["message"]
    assert result.json["error"]["fix"]


async def test_without_a_gui_session_nothing_is_written(run_service, plist_path, launchd):
    launchd.gui = False

    result = await run_service("install")

    assert (result.code, result.json["error"]["code"]) == (2, "no_gui_session")
    assert result.json["error"]["fix"]
    assert not plist_path.exists()
    assert launchd.verbs() == []


@pytest.mark.parametrize("action", ["install", "uninstall"])
async def test_non_macos_is_refused_without_running_anything(run_service, plist_path, action):
    result = await run_service(action, platform="linux", run_process=None)

    assert (result.code, result.json["error"]["code"]) == (2, "not_macos")
    assert not plist_path.exists()


@pytest.mark.parametrize("missing, code", [
    (".venv/bin/python", "no_venv"),
    ("web/dist/index.html", "no_web_build"),
    ("brew/ffmpeg", "no_ffmpeg"),
    (".env", "no_env_file"),
    ("config/director.yaml", "invalid_config"),
])
async def test_preflight_names_what_is_missing(run_service, checkout, plist_path, launchd, missing, code):
    (checkout / missing).unlink()

    result = await run_service("install")

    assert (result.code, result.json["error"]["code"]) == (2, code)
    assert result.json["error"]["fix"]
    assert not plist_path.exists() and launchd.verbs() == []


async def test_preflight_refuses_a_config_this_host_cannot_run(run_service, plist_path):
    result = await run_service("install", host_addresses=lambda: [])

    assert (result.code, result.json["error"]["code"]) == (2, "invalid_config")
    assert "bind_ip" in result.json["error"]["message"]
    assert not plist_path.exists()


async def test_ffmpeg_is_found_in_a_homebrew_directory_missing_from_path(run_service, checkout, plist_path,
                                                                        monkeypatch, tmp_path):
    monkeypatch.setattr(service, "FFMPEG_FALLBACK_DIRS", (str(checkout / "brew"),))

    result = await run_service("install", environ={"HOME": str(tmp_path / "home"), "PATH": str(tmp_path)})

    assert result.code == 0, result.out
    path = plistlib.loads(plist_path.read_bytes())["EnvironmentVariables"]["PATH"]
    assert path.split(":")[0] == str(checkout / "brew")


async def test_uninstall_stops_and_removes_the_agent_only(run_service, plist_path, checkout, launchd):
    await run_service("install")
    launchd.calls.clear()

    result = await run_service("uninstall")

    assert (result.code, result.json["data"]["changed"]) == (0, True)
    assert launchd.verbs() == ["bootout"] and not launchd.loaded
    assert not plist_path.exists()
    assert (checkout / "config/director.yaml").exists() and (checkout / ".env").exists()


async def test_uninstalling_what_is_not_installed_changes_nothing(run_service, launchd):
    result = await run_service("uninstall")

    assert (result.code, result.json["data"]["changed"]) == (0, False)
    assert launchd.verbs() == []


async def test_uninstall_keeps_the_agent_file_when_it_cannot_be_stopped(run_service, plist_path, launchd):
    await run_service("install")
    launchd.bootout_fails = True

    result = await run_service("uninstall")

    assert (result.code, result.json["error"]["code"]) == (2, "launchctl_failed")
    assert plist_path.exists()
