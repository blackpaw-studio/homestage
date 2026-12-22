"""`setup pair start|finish` against the director's real receiver API: one committed receiver, or none."""

from __future__ import annotations

import asyncio
import stat
from dataclasses import dataclass, field

import aiohttp
import pytest
import yaml

from director.api import build_api_app
from director.api_receiver import STATUS_FOR, install_receiver
from director.interfaces import Address
from director.receiver_setup import SetupError
from director.receiver_store import load
from director.sender import CredentialsRejected, ReceiverBusy
from tests.fakes import FakeSender
from tests.test_receiver_setup import SENTINEL, Rig

LIVING_ID = "AA:BB:CC:DD:EE:01"
PIN = "1234"
SESSION_ID = "session-0"  # Rig's first pairing session id: a bearer token, never printed
BIND_IP = "192.168.4.15"
START = ("pair", "start", "--receiver", LIVING_ID, "--json")
FINISH = ("pair", "finish", "--pin", PIN, "--json")
OTHER_SUBNET = [Address("192.168.1.10", 24, "eth1")]


class CliClock:
    """The CLI's clock. `sleep` moves the rig's time itself, or waits for the test to do it (`held`)."""

    def __init__(self, rig: Rig, held: bool = False) -> None:
        self._rig, self._held = rig, held
        self.sleeping = asyncio.Event()

    def __getattr__(self, name):
        return getattr(self._rig.clock, name)

    async def sleep(self, seconds: float) -> None:
        self.sleeping.set()
        if self._held:
            await self._rig.clock.sleep(seconds)
        else:
            await self._rig.clock.advance(seconds)


@dataclass
class Director:
    """A Rig served by the real app, and the `setup` CLI pointed at it."""

    rig: Rig
    cli: object
    make_deps: object
    state_dir: object
    http: aiohttp.ClientSession
    args: tuple[str, ...] = field(default=())

    async def run(self, *argv: str, clock: CliClock | None = None):
        deps = self.make_deps(http=self.http, clock=clock or CliClock(self.rig))
        run = await self.cli(*argv, *self.args, deps=deps)
        for secret in (SENTINEL, SESSION_ID):
            assert secret not in run.out + run.err
        return run

    @property
    def session_file(self):
        return self.state_dir / "setup-session.json"


@pytest.fixture
async def director(tmp_path, aiohttp_server, setup_cli, make_deps):
    rigs: list[Rig] = []
    sessions: list[aiohttp.ClientSession] = []

    async def serve(**rig_options) -> Director:
        rig = await Rig(tmp_path, **rig_options).__aenter__()
        rigs.append(rig)
        app = build_api_app(rig.runner)
        install_receiver(app, rig.setup)
        server = await aiohttp_server(app)
        state_dir = tmp_path / "state"
        config = tmp_path / "director.yaml"
        config.write_text(yaml.safe_dump({
            "hls": {}, "api": {"bind_ip": "127.0.0.1", "port": server.port},
            "location": {"lat": 41.0, "lon": -74.0, "tz": "UTC"}, "state_path": str(state_dir / "state.json")}))
        sessions.append(aiohttp.ClientSession())
        return Director(rig, setup_cli, make_deps, state_dir, sessions[-1], ("--config", str(config)))

    yield serve
    for session in sessions:
        await session.close()
    for rig in rigs:
        await rig.__aexit__(None, None, None)


def assert_problem(run, exit_code: int, code: str, fix: str) -> None:
    assert (run.code, run.json["error"]["code"]) == (exit_code, code), run.out
    assert fix in run.json["error"]["fix"], run.json["error"]["fix"]


async def test_start_shows_a_pin_and_keeps_the_session_owner_only(director):
    d = await director()
    run = await d.run(*START)
    assert run.code == 0, run.out
    assert run.json["data"]["receiver"]["name"] == "Living Room"
    assert d.rig.setup.active and d.rig.pyatv.begins == 1
    assert stat.S_IMODE(d.session_file.stat().st_mode) == 0o600


async def test_finish_in_a_separate_run_leaves_the_receiver_committed(director):
    d = await director()
    await d.run(*START)
    run = await d.run(*FINISH)
    assert run.code == 0, run.out
    assert run.json["data"]["changed"] is True and run.json["data"]["receiver"]["name"] == "Living Room"
    record, _ = load(d.rig.data_dir)
    assert (record.ip, record.bind_ip) == ("192.168.4.226", BIND_IP)
    assert d.rig.receiver == "ready" and not d.rig.setup.active and not d.session_file.exists()
    assert PIN not in run.out + run.err


async def test_the_test_card_is_not_cut_short(director):
    d = await director()
    await d.run(*START)
    clock = CliClock(d.rig, held=True)
    finish = asyncio.create_task(d.run(*FINISH, clock=clock))
    await asyncio.wait_for(clock.sleeping.wait(), 5)
    await d.rig.clock.advance(14)
    assert not finish.done() and d.rig.made[-1][1].open_sessions and load(d.rig.data_dir) is None
    await d.rig.clock.advance(1)
    assert (await asyncio.wait_for(finish, 5)).code == 0
    assert load(d.rig.data_dir) is not None


async def test_an_interrupted_finish_cancels_the_session(director):
    d = await director()
    await d.run(*START)
    clock = CliClock(d.rig, held=True)
    finish = asyncio.create_task(d.run(*FINISH, clock=clock))
    await asyncio.wait_for(clock.sleeping.wait(), 5)
    finish.cancel()
    with pytest.raises(asyncio.CancelledError):
        await finish
    assert not d.rig.setup.active and d.rig.receiver == "ready" and not d.session_file.exists()


async def test_rerunning_start_reuses_the_session_for_a_fresh_pin(director):
    d = await director()
    await d.run(*START)
    assert (await d.run(*START)).code == 0
    assert d.rig.pyatv.begins == 2
    assert (await d.run(*FINISH)).code == 0


async def test_start_with_an_address_scans_it(director):
    d = await director()
    run = await d.run(*START, "--ip", "192.168.4.226")
    assert run.code == 0, run.out
    assert d.rig.pyatv.scans[-1]["hosts"] == ["192.168.4.226"]


@pytest.mark.parametrize("argv", [
    ("pair", "start", "--receiver", "11:22:33:44:55:66", "--json"),
    ("pair", "start", "--receiver", "11:22:33:44:55:66", "--ip", "192.168.4.226", "--json"),
])
async def test_start_refuses_an_id_the_director_did_not_find(director, argv):
    d = await director()
    assert_problem(await d.run(*argv), 2, "not_found", "receivers scan")
    assert not d.rig.setup.active and d.rig.pyatv.begins == 0


async def test_start_while_the_web_wizard_is_pairing_is_busy(director):
    d = await director()
    await d.rig.setup.discover()
    await d.rig.setup.start_pair(LIVING_ID, "HomeStage")
    assert_problem(await d.run(*START), 2, "busy", "web UI")
    assert d.rig.setup.active and not d.session_file.exists()


@pytest.mark.parametrize("argv", [START, FINISH])
async def test_a_receiver_owned_by_the_config_cannot_be_paired(director, argv):
    d = await director()
    d.state_dir.mkdir()
    d.session_file.write_text(f'{{"session_id": "x", "receiver": "{LIVING_ID}"}}')
    d.rig.setup._managed = True
    assert_problem(await d.run(*argv), 2, "managed_by_config", "device:")


async def test_start_that_cannot_save_the_session_leaves_none_open(director):
    d = await director()
    d.state_dir.write_text("not a directory")
    assert_problem(await d.run(*START), 2, "session_not_saved", str(d.state_dir))
    assert not d.rig.setup.active and d.rig.receiver == "ready"


async def test_finish_without_start_says_to_start(director):
    d = await director()
    assert_problem(await d.run(*FINISH), 2, "no_session", "pair start")


async def test_a_malformed_pin_keeps_the_session(director):
    d = await director()
    await d.run(*START)
    assert_problem(await d.run("pair", "finish", "--pin", "12x", "--json"), 2, "bad_pin", "4 digits")
    assert (await d.run(*FINISH)).code == 0


async def test_a_wrong_pin_then_a_fresh_one(director):
    d = await director()
    await d.run(*START)
    assert_problem(await d.run("pair", "finish", "--pin", "9999", "--json"), 2, "pin_mismatch",
                   f"pair start --receiver {LIVING_ID}")
    assert (await d.run(*START)).code == 0
    assert (await d.run(*FINISH)).code == 0


async def test_an_expired_session_says_to_start_again(director):
    d = await director()
    await d.run(*START)
    await d.rig.clock.advance(121)
    assert_problem(await d.run(*FINISH), 2, "expired", "pair start")
    assert not d.session_file.exists()


async def test_no_address_on_the_receivers_subnet_lists_choices_and_keeps_the_pin(director):
    d = await director(previous=None)
    d.rig.setup._addresses = lambda: OTHER_SUBNET
    await d.run(*START)
    run = await d.run(*FINISH)
    assert_problem(run, 2, "no_address", "--bind-ip")
    assert [a["ip"] for a in run.json["data"]["addresses"]] == ["192.168.1.10"]
    assert (await d.run(*FINISH, "--bind-ip", "192.168.1.10")).code == 0
    assert load(d.rig.data_dir)[0].bind_ip == "192.168.1.10"


async def test_an_address_this_host_does_not_have_is_refused_before_the_pin_is_used(director):
    d = await director()
    await d.run(*START)
    assert_problem(await d.run(*FINISH, "--bind-ip", "192.168.4.99"), 2, "bad_address", "--bind-ip")
    assert (await d.run(*FINISH)).code == 0


async def test_the_address_the_config_fixes_is_used(director):
    d = await director()
    d.rig.setup._fixed_bind_ip = "192.168.1.10"
    await d.run(*START)
    assert (await d.run(*FINISH)).code == 0
    assert load(d.rig.data_dir)[0].bind_ip == "192.168.1.10"


def _failing_save(record, creds):
    raise OSError("disk full")


async def test_a_finish_interrupted_while_the_pin_is_sent_cancels_the_session(director):
    d = await director()
    await d.run(*START)
    sending, answered = asyncio.Event(), asyncio.Event()
    finish_pair = d.rig.setup.finish

    async def slow_finish(session_id: str, pin: str) -> None:
        sending.set()
        await answered.wait()
        await finish_pair(session_id, pin)

    d.rig.setup.finish = slow_finish
    finish = asyncio.create_task(d.run(*FINISH))
    await asyncio.wait_for(sending.wait(), 5)
    finish.cancel()
    with pytest.raises(asyncio.CancelledError):
        await finish
    answered.set()
    assert not d.rig.setup.active and not d.session_file.exists()


@pytest.mark.parametrize("options, exit_code, code", [
    ({"senders": {SENTINEL: FakeSender([ReceiverBusy("someone else")])}}, 2, "receiver_busy"),
    ({"senders": {SENTINEL: FakeSender([CredentialsRejected("rejected")])}}, 3, "test_failed"),
    ({"save_fn": _failing_save}, 2, "save_failed"),
])
async def test_a_failure_after_the_pin_leaves_no_session(director, options, exit_code, code):
    d = await director(**options)
    await d.run(*START)
    assert_problem(await d.run(*FINISH), exit_code, code, f"pair start --receiver {LIVING_ID}")
    assert not d.rig.setup.active and d.rig.receiver == "ready" and not d.session_file.exists()


async def test_every_director_error_code_has_an_exit_code_and_a_fix(director):
    d = await director()
    for code in STATUS_FOR:
        async def refuse(*_args, _code=code, **_kwargs):
            raise SetupError(_code)

        d.rig.setup.start_pair = refuse
        run = await d.run(*START)
        assert run.json["error"]["code"] == code
        assert run.code in (2, 3) and run.json["error"]["fix"], code


async def test_a_director_that_is_down_exits_3(director, tmp_path):
    d = await director()
    config = tmp_path / "down.yaml"
    config.write_text((tmp_path / "director.yaml").read_text().replace("port:", "port: 1 #"))
    d.args = ("--config", str(config))
    assert_problem(await d.run(*START), 3, "director_unreachable", "start the director first")
