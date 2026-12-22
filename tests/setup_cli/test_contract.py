"""The `director setup` contract: one JSON object, stable exit codes, no secret in any output."""

import json
import logging
import sys

import pytest
import yaml

from director.__main__ import main as director_main
from director.setup_cli.commands import ha, interfaces
from director.setup_cli.result import Result, UnreachableError, UserError
from tests.test_config import VALID

TOKEN = "SENTINEL-TOKEN-eyJhbGciOiJIUzI1NiJ9"

LEAVES = [
    (["init", "--target", "docker", "--bind-ip", "192.168.1.10", "--lat", "51.5", "--lon", "-0.1",
      "--tz", "Europe/London"], "init"),
    (["interfaces"], "interfaces"),
    (["ha", "check"], "ha.check"),
    (["receivers", "scan", "--ip", "192.168.1.20"], "receivers.scan"),
    (["pair", "start", "--receiver", "AA:BB"], "pair.start"),
    (["pair", "finish", "--pin", "0123"], "pair.finish"),
    (["calendars", "list"], "calendars.list"),
    (["calendars", "set", "calendar.home", "calendar.work"], "calendars.set"),
    (["doctor", "--play"], "doctor"),
    (["service", "install"], "service.install"),
    (["service", "uninstall"], "service.uninstall"),
]


@pytest.fixture
def command(monkeypatch):
    """Replace `interfaces`'s run with the test's own coroutine."""
    def use(run):
        monkeypatch.setattr(interfaces, "run", run)

    return use


@pytest.mark.parametrize("argv, step", [
    (["ha", "check", "--nope", "--json"], "ha.check"),
    (["pair", "finish", "--json"], "pair.finish"),
    (["ha", "--json"], "ha"),
    (["--json"], "setup"),
    (["bogus", "--json"], "setup"),
])
async def test_bad_arguments_under_json_give_one_object_and_exit_2(setup_cli, argv, step):
    run = await setup_cli(*argv)

    assert run.code == 2
    body = run.json
    assert (body["schema"], body["step"], body["ok"], body["data"]) == (1, step, False, {})
    assert body["error"]["code"] == "bad_arguments"
    assert body["error"]["message"] and body["error"]["fix"]


async def test_bad_arguments_without_json_explain_on_stderr(setup_cli):
    run = await setup_cli("pair", "finish")

    assert (run.code, run.out) == (2, "")
    assert "--pin" in run.err and "fix:" in run.err


@pytest.mark.parametrize("flag", [["--ha-token", TOKEN], [f"--ha-token={TOKEN}"]])
async def test_a_secret_passed_as_a_flag_is_not_echoed(setup_cli, flag):
    run = await setup_cli("ha", "check", "--json", *flag)

    assert run.code == 2
    assert "--ha-token" in run.json["error"]["message"]
    assert TOKEN not in run.out + run.err


@pytest.mark.parametrize("argv", [
    ["--ha-token", TOKEN, "ha", "check"],
    ["ha", "check", f"--json={TOKEN}"],
    ["init", "--lat", TOKEN],
])
async def test_an_argument_argparse_rejects_is_not_echoed(setup_cli, argv):
    run = await setup_cli(*argv, "--json")

    assert (run.code, run.json["error"]["code"]) == (2, "bad_arguments")
    assert TOKEN not in run.out + run.err


async def test_help_exits_0(setup_cli, capsys):
    run = await setup_cli("pair", "start", "--help")

    assert run.code == 0
    assert "--receiver" in capsys.readouterr().out


@pytest.mark.parametrize("argv, step", LEAVES, ids=[step for _, step in LEAVES])
async def test_unfilled_steps_say_not_implemented(setup_cli, argv, step):
    run = await setup_cli(*argv, "--json")

    body = run.json
    if body["error"]["code"] != "not_implemented":
        pytest.skip(f"{step} is implemented")
    assert (run.code, body["step"], body["ok"]) == (1, step, False)


async def test_an_exception_carrying_the_token_reports_only_its_type(setup_cli, make_deps, command):
    async def run(args, deps):
        raise RuntimeError(f"401 for {deps.environ['HOMEVIEW_HA_TOKEN']}")

    command(run)
    result = await setup_cli("interfaces", "--json", deps=make_deps(environ={"HOMEVIEW_HA_TOKEN": TOKEN}))

    assert result.code == 1
    assert result.json["error"]["code"] == "internal_error"
    assert "RuntimeError" in result.json["error"]["message"]
    assert TOKEN not in result.out + result.err


@pytest.mark.parametrize("as_json", [["--json"], []])
async def test_known_secrets_are_masked_wherever_a_command_puts_them(setup_cli, make_deps, command, as_json,
                                                                    tmp_path):
    async def run(args, deps):
        token, custom = deps.environ["HOMEVIEW_HA_TOKEN"], deps.environ["MY_HA"]
        print("printed", token)
        print("to stderr", custom, file=sys.stderr)
        logging.getLogger("director.setup_cli").warning("logged %s", token)
        return Result.failure(2, "boom", f"message {token}", f"fix {custom}",
                              data={"nested": [{token: f"Bearer {custom}"}]})

    command(run)
    (tmp_path / "secrets.env").write_text("MY_HA=custom-name-secret-value\n")
    result = await setup_cli("interfaces", "--env-file", "secrets.env", *as_json,
                             deps=make_deps(environ={"HOMEVIEW_HA_TOKEN": TOKEN}))

    everything = result.out + result.err
    assert result.code == 2
    assert TOKEN not in everything and "custom-name-secret-value" not in everything
    assert "***" in everything
    if as_json:
        assert result.json["error"]["code"] == "boom"  # printing and logging stayed off stdout


async def test_the_token_env_named_by_the_config_is_a_secret(setup_cli, make_deps, command, tmp_path):
    async def run(args, deps):
        return Result.success({"echo": deps.environ["HOUSE"]})

    command(run)
    (tmp_path / "d.yaml").write_text(yaml.safe_dump({"ha": {"url": "http://ha.lan:8123", "token_env": "HOUSE"}}))
    result = await setup_cli("interfaces", "--json", "--config", "d.yaml",
                             deps=make_deps(environ={"HOUSE": TOKEN}))

    assert result.json["data"] == {"echo": "***"}


@pytest.mark.parametrize("config", [
    {"ha": None, "map_tiles": {"key_env": "HOUSE"}},
    {"ha": {"url": "http://ha.lan:8123", "token_env": "HOUSE"}, "map_tiles": None},
    {"ha": "not a section", "map_tiles": {"key_env": "HOUSE"}},
])
async def test_an_empty_config_section_does_not_hide_the_others_secret(setup_cli, make_deps, command, tmp_path,
                                                                      config):
    async def run(args, deps):
        return Result.success({"echo": deps.environ["HOUSE"]})

    command(run)
    (tmp_path / "d.yaml").write_text(yaml.safe_dump(config))
    result = await setup_cli("interfaces", "--json", "--config", "d.yaml",
                             deps=make_deps(environ={"HOUSE": TOKEN}))

    assert result.json["data"] == {"echo": "***"}


async def test_env_file_values_reach_the_command_and_the_environment_wins(setup_cli, make_deps, command, tmp_path):
    seen = {}

    async def run(args, deps):
        seen.update(deps.environ)
        return Result.success({"changed": False})

    command(run)
    (tmp_path / ".env").write_text("A=from-file\nB=from-file\n")
    result = await setup_cli("interfaces", "--json", deps=make_deps(environ={"A": "from-env"}))

    assert (result.code, seen) == (0, {"A": "from-env", "B": "from-file"})
    assert result.json == {"schema": 1, "step": "interfaces", "ok": True, "data": {"changed": False}, "error": None}


async def test_a_broken_env_file_is_a_user_problem_that_does_not_quote_it(setup_cli, tmp_path):
    (tmp_path / ".env").write_text(f'HOMEVIEW_HA_TOKEN="{TOKEN}\n')

    run = await setup_cli("interfaces", "--json")

    assert (run.code, run.json["error"]["code"]) == (2, "invalid_env_file")
    assert TOKEN not in run.out + run.err


async def test_data_that_is_not_json_is_a_bug_that_still_reports_as_json(setup_cli, command):
    async def run(args, deps):
        return Result.success({"when": object()})

    command(run)
    result = await setup_cli("interfaces", "--json")

    assert (result.code, result.json["error"]["code"]) == (1, "internal_error")


@pytest.mark.parametrize("error, code", [(UserError, 2), (UnreachableError, 3)])
async def test_raised_setup_errors_keep_their_exit_code_and_fix(setup_cli, monkeypatch, error, code):
    async def run(args, deps):
        raise error("some_code", "what happened", "what to do")

    monkeypatch.setattr(ha, "run", run)
    result = await setup_cli("ha", "check", "--json")

    assert result.code == code
    assert result.json["error"] == {"code": "some_code", "message": "what happened", "fix": "what to do"}


@pytest.mark.parametrize("exit_code", [2, 3])
def test_user_and_dependency_failures_require_a_fix(exit_code):
    with pytest.raises(ValueError):
        Result.failure(exit_code, "code", "message")


def test_director_dispatches_setup_before_requiring_a_config(make_deps, capsys):
    code = director_main(["setup", "ha", "check", "--json"], setup_deps=make_deps())

    body = json.loads(capsys.readouterr().out)
    assert (code, body["step"]) == (2, "ha.check")  # the command ran: it asked for the config itself


# ---- director --env-file -------------------------------------------------------


@pytest.fixture
def director_env(monkeypatch, tmp_path):
    """A valid config, and no leftovers from the names the env files here set."""
    for name in ("SETUP_TEST_NEW", "SETUP_TEST_KEPT", "HOMEVIEW_CREDS", "HOMEVIEW_CREDS_FILE"):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    (tmp_path / "director.yaml").write_text(yaml.safe_dump(VALID))
    return monkeypatch


def _check(*extra):
    return director_main(["--config", "director.yaml", "--check-config", *extra],
                         host_ips=lambda: [VALID["hls"]["bind_ip"]])


def test_director_env_file_fills_missing_variables_only(director_env, tmp_path):
    import os

    director_env.setenv("SETUP_TEST_KEPT", "from-env")
    (tmp_path / "d.env").write_text("SETUP_TEST_NEW=from-file\nSETUP_TEST_KEPT=from-file\n")

    assert _check("--env-file", "d.env") == 0
    assert (os.environ["SETUP_TEST_NEW"], os.environ["SETUP_TEST_KEPT"]) == ("from-file", "from-env")


def test_director_env_file_that_is_missing_is_a_config_error(director_env, capsys):
    assert _check("--env-file", "absent.env") == 2
    assert "absent.env" in capsys.readouterr().err
