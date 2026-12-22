"""A config that cannot be loaded is described without quoting it: any line may hold a camera password."""

from __future__ import annotations

from pathlib import Path

import pytest

from director.config import HaConfig
from director.setup_cli.ha_probe import probe
from director.setup_cli.result import UnreachableError

PASSWORD = "hunter2pass"
# One per command that reads the config.
COMMANDS = [
    ("doctor",),
    ("ha", "check"),
    ("calendars", "list"),
    ("calendars", "set", "calendar.family"),
    ("pair", "start", "--receiver", "AA:BB:CC:DD:EE:01"),
    ("pair", "finish", "--pin", "1234"),
    ("service", "install"),
]


@pytest.fixture
def run_with_config(setup_cli, make_deps, tmp_path):
    """Run a command against `text` as the config, on a host that gets `service install` that far."""
    for path in (".venv/bin/python", "web/dist/index.html", "bin/ffmpeg"):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).touch(mode=0o755)

    async def run(text: str, *argv: str):
        Path("director.yaml").write_text(text)
        deps = make_deps(platform="darwin", environ={"HOME": str(tmp_path), "PATH": str(tmp_path / "bin")})
        return await setup_cli(*argv, "--json", "--config", "director.yaml", deps=deps)

    return run


@pytest.mark.parametrize("argv", COMMANDS, ids=" ".join)
async def test_a_yaml_error_names_the_place_without_quoting_the_line(run_with_config, argv):
    run = await run_with_config(f"api: {{}}\nsource_url: rtsp://user:{PASSWORD}@cam/live: x\n", *argv)

    assert run.code == 2
    assert PASSWORD not in run.out + run.err
    assert "line 2, column" in run.json["error"]["message"] + str(run.json["data"])


@pytest.mark.parametrize("text", [
    f"password: *{PASSWORD}\n",  # the parser names the alias it cannot find
    f"password: !{PASSWORD} x\n",  # ... and the tag it cannot construct
    f"password: !!int {PASSWORD}\n",  # not a YAML error at all, and it quotes the value
], ids=["alias", "tag", "int"])
async def test_a_yaml_problem_does_not_repeat_what_it_choked_on(run_with_config, text):
    run = await run_with_config(text, "ha", "check")

    assert run.code == 2 and run.json["error"]["code"] == "invalid_config"
    assert PASSWORD not in run.out + run.err


@pytest.mark.parametrize("field", [
    f"allowed_hosts: ['rtsp://user:{PASSWORD}@cam']",
    f"location: {{lat: 1, lon: 1, tz: 'rtsp://user:{PASSWORD}@cam'}}",
    f"'rtsp://user:{PASSWORD}@cam': 1",
], ids=["value", "timezone", "unknown key"])
async def test_a_rejected_url_is_masked_where_the_error_repeats_it(run_with_config, field):
    run = await run_with_config(f"{field}\n", "doctor")

    assert run.code == 2 and PASSWORD not in run.out + run.err


async def test_an_unreachable_home_assistant_is_named_without_credentials():
    async def refuse(url: str):
        raise OSError("refused")

    # Validation refuses credentials in ha.url; the message must not depend on that.
    cfg = HaConfig.model_construct(url=f"http://user:{PASSWORD}@ha.local:8123", token_env="HA_TOKEN")

    with pytest.raises(UnreachableError) as raised:
        await probe(cfg, "token", refuse)

    assert PASSWORD not in raised.value.message and "ha.local:8123" in raised.value.message
