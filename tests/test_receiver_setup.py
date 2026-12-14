"""The setup wizard's controller: one pairing session from PIN to committed receiver, or restored."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from director.card.test_card import TEST_CARD_ID
from director.config import Credentials, DeviceConfig
from director.interfaces import Address
from director.pairing_gate import PairingGate
from director.receiver_pyatv import PyatvReceivers
from director.receiver_runtime import ReceiverRuntime, ReceiverSlot, SlotSender
from director.receiver_setup import ReceiverSetup, SetupError
from director.receiver_store import CREDS_FILE, RECORD_FILE, load, save
from director.remuxer import CardParams
from director.runner import Runner
from director.sender import CredentialsRejected, ReceiverBusy
from director.state_store import StateStore
from tests.fakes import (
    FakeClock, FakePyatv, FakeRemuxer, FakeRemuxerFactory, FakeScanConfig, FakeSender, FakeSettings, FakeSplicer, FakeSun,
    settle,
)
from tests.test_receiver_store import RECORD
from tests.test_runner import GOLDEN, GOLDEN_START, FRI, FakeHaStates, at, settings

NY = ZoneInfo("America/New_York")
SENTINEL = "SENTINEL-SECRET-7f3a9c"
LIVING = FakeScanConfig("Living Room", "192.168.4.226", "HomeAccessory17,1", identifier="AA:BB:CC:DD:EE:01")
ADDRESSES = [Address("192.168.4.15", 24, "eth0"), Address("192.168.1.10", 24, "eth1")]
OLD = ReceiverRuntime("Old", DeviceConfig(ip="192.168.4.200"), Credentials("OLD-CREDS"), "192.168.4.15")


class FlakyEndpoint:
    """An HLS endpoint whose bind fails on addresses this host no longer has."""

    def __init__(self) -> None:
        self.gone: set[str] = set()
        self.bound: str | None = None

    async def bind(self, ip: str | None) -> None:
        if ip in self.gone:
            raise OSError(99, "Cannot assign requested address")
        self.bound = ip


class Rig:
    """A real runner and slot over fake senders, remuxer, clock and pyatv."""

    def __init__(self, tmp_path, previous: ReceiverRuntime | None = OLD, start: datetime = at(FRI, 12),
                 senders: dict | None = None, save_fn=None, credentials: str = SENTINEL, endpoint=None) -> None:
        self.clock = FakeClock(start)
        self.gate = PairingGate(self.clock, token=iter(f"session-{i}" for i in range(100)).__next__)
        self.remuxer = FakeRemuxer()
        self.senders = senders or {}
        self.made: list[tuple[str, FakeSender]] = []
        self.slot = ReceiverSlot(self._sender_for, lambda ip: f"http://{ip}:8765", endpoint)
        self.previous = previous
        self.data_dir = tmp_path / "data"
        self.pyatv = FakePyatv([LIVING], credentials=credentials)
        self.runner = Runner(lambda: NY, SlotSender(self.slot), FakeRemuxerFactory(), FakeSplicer(), StateStore(tmp_path / "state.json"),
                             self.clock, FakeSettings(settings(GOLDEN)), FakeSun(NY), FakeHaStates(),
                             max_sleep_s=3 * 24 * 3600, configured=previous is not None)
        self.setup = ReceiverSetup(
            runner=self.runner, slot=self.slot,
            receivers=PyatvReceivers(scan=self.pyatv.scan, pair=self.pyatv.pair, environ=self.pyatv.environ),
            save=save_fn or (lambda record, creds: save(self.data_dir, record, creds)),
            clock=self.clock, remuxer=self.remuxer, addresses=lambda: ADDRESSES, gate=self.gate)
        self.task: asyncio.Task | None = None

    def _sender_for(self, runtime: ReceiverRuntime) -> FakeSender:
        sender = self.senders.get(runtime.credentials.reveal()) or FakeSender()
        self.made.append((runtime.credentials.reveal(), sender))
        return sender

    async def __aenter__(self) -> "Rig":
        if self.previous is not None:
            await self.slot.apply(self.previous)
        self.task = asyncio.create_task(self.runner.run())
        await settle()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.setup.close()
        await self.gate.close()
        await self.runner.shutdown()
        await asyncio.wait_for(self.task, 1)

    @property
    def receiver(self) -> str:
        return self.runner.status()["receiver"]

    async def paired(self, client_name: str = "HomeStage") -> str:
        await self.setup.discover()
        sid = await self.setup.start_pair("AA:BB:CC:DD:EE:01", client_name)
        await self.setup.finish(sid, "1234")
        return sid

    async def tested(self, bind_ip: str = "192.168.4.15") -> str:
        sid = await self.paired()
        await self.setup.test(sid, bind_ip)
        return sid


async def test_a_full_session_commits_the_new_receiver_and_resumes_rules(tmp_path):
    async with Rig(tmp_path) as rig:
        sid = await rig.paired("HomeStage (test)")
        assert rig.receiver == "setup"
        result = await rig.setup.test(sid, "192.168.4.15")
        assert result == {"seconds": 15, "bind_ip": "192.168.4.15"}
        assert rig.slot.current.credentials.reveal() == SENTINEL
        assert rig.remuxer.params[-1] == CardParams(TEST_CARD_ID)
        assert rig.made[-1][1].sessions[-1].open
        await rig.setup.commit(sid)
        assert rig.receiver == "ready" and not rig.setup.active
        record, creds = load(rig.data_dir)
        assert (record.name, record.ip, record.bind_ip, record.client_name) == (
            "Living Room", "192.168.4.226", "192.168.4.15", "HomeStage (test)")
        assert creds.reveal() == SENTINEL
        assert not rig.remuxer.running and rig.made[-1][1].open_sessions == []
        assert rig.setup.committed().name == "Living Room"


async def test_only_one_session_at_a_time(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()
        await rig.setup.start_pair("AA:BB:CC:DD:EE:01", "HomeStage")
        with pytest.raises(SetupError) as err:
            await rig.setup.start_pair("AA:BB:CC:DD:EE:01", "HomeStage")
        assert err.value.code == "busy"
        with pytest.raises(SetupError) as err:
            await rig.setup.start_pair("AA:BB:CC:DD:EE:01", "HomeStage", session_id="session-9")
        assert err.value.code == "busy"


async def test_a_wrong_pin_then_a_retry_with_the_same_id_runs_a_new_begin(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()
        sid = await rig.setup.start_pair("AA:BB:CC:DD:EE:01", "HomeStage")
        with pytest.raises(SetupError) as err:
            await rig.setup.finish(sid, "9999")
        assert err.value.code == "pin_mismatch" and rig.setup.active
        assert await rig.setup.start_pair("AA:BB:CC:DD:EE:01", "HomeStage", session_id=sid) == sid
        assert rig.pyatv.begins == 2
        await rig.setup.finish(sid, "1234")


async def test_an_unknown_receiver_is_not_found(tmp_path):
    async with Rig(tmp_path) as rig:
        with pytest.raises(SetupError) as err:
            await rig.setup.start_pair("AA:BB:CC:DD:EE:99", "HomeStage")
        assert err.value.code == "not_found" and not rig.setup.active and rig.receiver == "ready"


async def test_a_scanned_receiver_can_be_paired(tmp_path):
    async with Rig(tmp_path) as rig:
        found = await rig.setup.scan("192.168.4.226")
        assert found.name == "Living Room"
        assert await rig.setup.scan("192.168.4.99") is None
        await rig.setup.start_pair(found.airplay_service.identifier, "HomeStage")


async def test_expiry_restores_and_frees_the_session(tmp_path):
    async with Rig(tmp_path) as rig:
        sid = await rig.tested()
        assert rig.slot.current.credentials.reveal() == SENTINEL
        await rig.clock.advance(601)  # a tested session lasts 10 minutes
        assert not rig.setup.active and rig.receiver == "ready"
        assert rig.slot.current is OLD
        with pytest.raises(SetupError) as err:
            await rig.setup.commit(sid)
        assert err.value.code == "expired"
        await rig.setup.discover()
        await rig.setup.start_pair("AA:BB:CC:DD:EE:01", "HomeStage")  # the slot is free again


async def test_each_successful_step_restarts_the_two_minutes(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()
        sid = await rig.setup.start_pair("AA:BB:CC:DD:EE:01", "HomeStage")
        await rig.clock.advance(100)
        await rig.setup.finish(sid, "1234")
        await rig.clock.advance(100)
        assert rig.setup.active
        await rig.clock.advance(21)
        assert not rig.setup.active


@pytest.mark.parametrize("how", ["cancel", "abort"])
@pytest.mark.parametrize("before", ["ready", "halted", "unconfigured"])
async def test_cancel_and_abort_restore_the_previous_receiver_and_state(tmp_path, how, before):
    previous = None if before == "unconfigured" else OLD
    senders = {"OLD-CREDS": FakeSender([CredentialsRejected("pair-verify rejected")])} if before == "halted" else None
    async with Rig(tmp_path, previous=previous, start=at(FRI, 18, 0), senders=senders) as rig:
        if before == "halted":
            await rig.clock.advance_to(GOLDEN_START)
        assert rig.receiver == before
        await rig.tested()
        await getattr(rig.setup, how)()
        await getattr(rig.setup, how)()  # idempotent
        assert rig.receiver == before and not rig.setup.active
        assert rig.slot.current is previous
        assert not rig.remuxer.running and load(rig.data_dir) is None
        assert all(h.closed for h in rig.pyatv.handlers)


async def test_rejected_credentials_during_the_test_restore(tmp_path):
    senders = {SENTINEL: FakeSender([CredentialsRejected("pair-verify rejected")])}
    async with Rig(tmp_path, senders=senders) as rig:
        sid = await rig.paired()
        with pytest.raises(SetupError) as err:
            await rig.setup.test(sid, "192.168.4.15")
        assert err.value.code == "test_failed"
        assert not rig.setup.active and rig.slot.current is OLD and rig.receiver == "ready"
        assert not rig.remuxer.running


async def test_a_busy_receiver_during_the_test_keeps_the_session(tmp_path):
    senders = {SENTINEL: FakeSender([ReceiverBusy("someone else")])}
    async with Rig(tmp_path, senders=senders) as rig:
        sid = await rig.paired()
        with pytest.raises(SetupError) as err:
            await rig.setup.test(sid, "192.168.4.15")
        assert err.value.code == "receiver_busy" and rig.setup.active
        assert not rig.remuxer.running
        await rig.setup.test(sid, "192.168.4.15")
        await rig.setup.commit(sid)


async def test_a_failing_save_restores_and_leaves_the_files_unchanged(tmp_path):
    def failing_save(record, creds):
        raise OSError("disk full")

    async with Rig(tmp_path, save_fn=failing_save) as rig:
        save(rig.data_dir, RECORD, Credentials("OLD-FILE-CREDS"))
        before = {p.name: p.read_text() for p in rig.data_dir.iterdir()}
        sid = await rig.tested()
        with pytest.raises(SetupError) as err:
            await rig.setup.commit(sid)
        assert err.value.code == "save_failed"
        assert {p.name: p.read_text() for p in rig.data_dir.iterdir()} == before
        assert rig.slot.current is OLD and rig.receiver == "ready" and not rig.setup.active


async def test_expiry_firing_during_finish_does_not_double_restore(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()
        sid = await rig.setup.start_pair("AA:BB:CC:DD:EE:01", "HomeStage")
        gate = asyncio.Event()
        handler = rig.pyatv.handlers[-1]
        original = handler.finish

        async def slow_finish():
            await gate.wait()
            await original()

        handler.finish = slow_finish
        resumes = []
        real_resume = rig.runner.resume_receiver

        async def counting_resume(reconfigured, lost=None):
            resumes.append(reconfigured)
            await real_resume(reconfigured, lost)

        rig.runner.resume_receiver = counting_resume
        finishing = asyncio.create_task(rig.setup.finish(sid, "1234"))
        await rig.clock.advance(119)
        await rig.clock.advance(5)  # the deadline passes while finish holds the lock
        gate.set()
        await finishing
        await settle()
        assert rig.setup.active and resumes == []  # finish renewed the deadline before expiry looked
        await rig.setup.cancel()
        assert resumes == [False]


async def test_commit_from_halted_ends_idle_and_plays_the_due_rule(tmp_path):
    senders = {"OLD-CREDS": FakeSender([CredentialsRejected("pair-verify rejected")])}
    async with Rig(tmp_path, start=at(FRI, 18, 0), senders=senders) as rig:
        await rig.clock.advance_to(GOLDEN_START)
        assert rig.receiver == "halted"
        sid = await rig.tested()
        await rig.setup.commit(sid)
        await settle()
        assert rig.receiver == "ready" and rig.runner.status()["state"] == "playing"
        assert rig.runner.status()["error"] is None


async def test_the_test_card_stops_at_15_seconds(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.tested()
        session = rig.made[-1][1].sessions[-1]
        await rig.clock.advance(14)
        assert session.open and rig.remuxer.running
        await rig.clock.advance(1)
        assert not session.open and not rig.remuxer.running
        assert rig.setup.active  # the user still answers "I see it"


async def test_a_bad_pairing_name_is_refused_before_anything_stops(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()
        with pytest.raises(SetupError) as err:
            await rig.setup.start_pair("AA:BB:CC:DD:EE:01", "bad\x07name")
        assert err.value.code == "bad_name" and rig.receiver == "ready" and not rig.setup.active


async def test_steps_out_of_order_are_refused(tmp_path):
    async with Rig(tmp_path) as rig:
        with pytest.raises(SetupError) as err:
            await rig.setup.finish("session-0", "1234")
        assert err.value.code == "no_session"
        await rig.setup.discover()
        sid = await rig.setup.start_pair("AA:BB:CC:DD:EE:01", "HomeStage")
        with pytest.raises(SetupError) as err:
            await rig.setup.test(sid, "192.168.4.15")
        assert err.value.code == "not_paired"
        await rig.setup.finish(sid, "1234")
        with pytest.raises(SetupError) as err:
            await rig.setup.commit(sid)
        assert err.value.code == "not_tested"
        with pytest.raises(SetupError) as err:
            await rig.setup.finish("wrong-id", "1234")
        assert err.value.code == "no_session"


async def test_the_test_address_must_be_one_of_this_hosts(tmp_path):
    async with Rig(tmp_path) as rig:
        sid = await rig.paired()
        with pytest.raises(SetupError) as err:
            await rig.setup.test(sid, "192.168.4.99")
        assert err.value.code == "bad_address" and rig.setup.active


async def test_network_lists_addresses_and_recommends_the_receivers_subnet(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.paired()
        network = rig.setup.network()
        assert network == {
            "addresses": [{"ip": "192.168.4.15", "interface": "eth0", "same_network": True},
                          {"ip": "192.168.1.10", "interface": "eth1", "same_network": False}],
            "recommended": "192.168.4.15", "fixed": None}


async def test_nothing_about_the_credentials_reaches_the_logs(tmp_path, caplog):
    with caplog.at_level(logging.DEBUG):
        async with Rig(tmp_path) as rig:
            sid = await rig.tested()
            await rig.setup.commit(sid)
    assert SENTINEL not in caplog.text
    assert SENTINEL not in (rig.data_dir / RECORD_FILE).read_text()
    assert SENTINEL in (rig.data_dir / CREDS_FILE).read_text()
    assert json.loads((rig.data_dir / RECORD_FILE).read_text())["client_name"] == "HomeStage"


@pytest.mark.parametrize("how", ["cancel", "expire"])
async def test_when_the_old_receiver_cannot_come_back_nothing_plays_and_it_halts(tmp_path, how):
    """Re-pair after the host lost its old address: the restore fails, so nothing is left in the
    slot and the runner halts with a reason, rather than playing to the untested-and-unsaved candidate."""
    endpoint = FlakyEndpoint()
    async with Rig(tmp_path, endpoint=endpoint) as rig:
        await rig.tested("192.168.1.10")
        endpoint.gone.add("192.168.4.15")
        played = sum(len(sender.sessions) for _, sender in rig.made)  # the test card
        if how == "cancel":
            await rig.setup.cancel()
        else:
            await rig.clock.advance(601)
            await settle()
        assert rig.slot.current is None and endpoint.bound is None
        status = rig.runner.status()
        assert status["receiver"] == "halted" and status["error"] == "receiver_restore_failed"
        await rig.clock.advance_to(GOLDEN_START)
        await settle()
        assert sum(len(sender.sessions) for _, sender in rig.made) == played


async def test_a_new_code_after_testing_keeps_going_when_the_old_address_is_gone(tmp_path):
    endpoint = FlakyEndpoint()
    async with Rig(tmp_path, endpoint=endpoint) as rig:
        sid = await rig.tested("192.168.1.10")
        endpoint.gone.add("192.168.4.15")
        assert await rig.setup.start_pair("AA:BB:CC:DD:EE:01", "HomeStage", session_id=sid) == sid
        assert rig.receiver == "setup"
        with pytest.raises(SetupError) as err:
            await rig.setup.commit(sid)
        assert err.value.code == "not_tested"


async def test_a_new_code_for_a_different_receiver_is_busy(tmp_path):
    """The session belongs to the receiver it was opened for; another one needs a cancel first."""
    kitchen = FakeScanConfig("Kitchen", "192.168.4.227", "HomeAccessory17,1", identifier="AA:BB:CC:DD:EE:02")
    async with Rig(tmp_path) as rig:
        rig.pyatv.devices.append(kitchen)
        await rig.setup.discover()
        sid = await rig.setup.start_pair("AA:BB:CC:DD:EE:01", "HomeStage")
        with pytest.raises(SetupError) as err:
            await rig.setup.start_pair("AA:BB:CC:DD:EE:02", "HomeStage", session_id=sid)
        assert err.value.code == "busy" and rig.pyatv.begins == 1
        await rig.setup.cancel()
        sid = await rig.setup.start_pair("AA:BB:CC:DD:EE:02", "HomeStage")
        await rig.setup.finish(sid, "1234")
        await rig.setup.test(sid, "192.168.4.15")
        await rig.setup.commit(sid)
        assert load(rig.data_dir)[0].name == "Kitchen"


async def test_a_new_code_with_an_edited_pairing_name_pairs_under_that_name(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()
        sid = await rig.setup.start_pair("AA:BB:CC:DD:EE:01", "HomeStage")
        assert await rig.setup.start_pair("AA:BB:CC:DD:EE:01", "Den Director", session_id=sid) == sid
        assert rig.pyatv.handlers[-1].name == "Den Director"
        await rig.setup.finish(sid, "1234")
        await rig.setup.test(sid, "192.168.4.15")
        await rig.setup.commit(sid)
        assert load(rig.data_dir)[0].client_name == "Den Director"


async def test_a_save_that_fails_with_a_non_os_error_still_restores(tmp_path):
    def broken(record, creds):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    async with Rig(tmp_path, save_fn=broken) as rig:
        sid = await rig.tested()
        with pytest.raises(SetupError) as err:
            await rig.setup.commit(sid)
        assert err.value.code == "save_failed"
        assert not rig.setup.active and rig.slot.current == OLD and rig.receiver == "ready"


async def test_cleanup_failures_log_the_error_type_only(tmp_path, caplog):
    """A failing stop can carry anything in its message (a URL, a token); cleanup logs only the type."""
    async with Rig(tmp_path) as rig:
        await rig.tested()
        session = rig.made[-1][1].sessions[-1]

        async def leaky_stop():
            raise RuntimeError(f"stop failed for {SENTINEL}")

        session.stop = leaky_stop
        with caplog.at_level(logging.DEBUG):
            await rig.setup.cancel()
        assert "RuntimeError" in caplog.text and SENTINEL not in caplog.text
        assert not rig.setup.active and rig.receiver == "ready"


async def test_after_the_test_card_starts_the_session_lasts_ten_minutes_from_each_step(tmp_path):
    """Reading the "I don't" tips mustn't force a re-pair: tested sessions get 10 minutes."""
    async with Rig(tmp_path) as rig:
        sid = await rig.tested()
        await rig.clock.advance(300)
        await settle()
        assert rig.setup.active
        await rig.setup.test(sid, "192.168.4.15")  # Play test again renews it
        await rig.clock.advance(599)
        await settle()
        assert rig.setup.active
        await rig.clock.advance(2)
        await settle()
        assert not rig.setup.active and rig.slot.current == OLD and rig.receiver == "ready"
        with pytest.raises(SetupError) as err:
            await rig.setup.commit(sid)
        assert err.value.code == "expired"


async def test_a_failed_retest_on_another_address_cannot_commit_the_untested_one(tmp_path):
    """Tested fine on A, then busy on B: B is in the slot untested, so commit must refuse."""
    senders = {SENTINEL: FakeSender([None, ReceiverBusy("someone else")])}
    async with Rig(tmp_path, senders=senders) as rig:
        sid = await rig.tested("192.168.4.15")
        with pytest.raises(SetupError) as err:
            await rig.setup.test(sid, "192.168.1.10")
        assert err.value.code == "receiver_busy" and rig.setup.active
        with pytest.raises(SetupError) as err:
            await rig.setup.commit(sid)
        assert err.value.code == "not_tested"
        assert load(rig.data_dir) is None


async def test_pairing_is_busy_while_an_apple_tv_holds_the_shared_gate(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()

        async def never(_lease):
            return None

        lease = rig.gate.acquire("apple_tv", never)
        with pytest.raises(SetupError) as err:
            await rig.setup.start_pair("AA:BB:CC:DD:EE:01", "HomeStage")
        assert err.value.code == "busy" and rig.receiver == "ready" and rig.pyatv.begins == 0
        with pytest.raises(SetupError) as err:
            await rig.setup.finish(lease.id, "1234")
        assert err.value.code == "busy"
        rig.gate.release(lease)
        await rig.setup.start_pair("AA:BB:CC:DD:EE:01", "HomeStage")
        with pytest.raises(Exception) as err:
            rig.gate.acquire("apple_tv", never)
        assert err.value.code == "busy"
