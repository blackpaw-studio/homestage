"""Add Apple TV: find, then Code 1 (AirPlay), then Code 2 (Companion) or skip, on the shared pairing gate."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import pytest
from pyatv.const import Protocol

from director.apple_tv_pyatv import PyatvAppleTvs
from director.apple_tv_setup import AppleTvSetup, AppleTvSetupError
from director.apple_tv_store import CREDS_DIR, MAX_DEVICES, AppleTv, AppleTvCreds, AppleTvStore
from director.config import Credentials
from director.pairing_gate import PairingGate
from tests.fakes import FakeAtvConfig, FakeClock, FakePyatv, settle

START = datetime(2026, 12, 7, 21, tzinfo=timezone.utc)
AIR, COMP = "SENTINEL-AIR-c0de", "SENTINEL-COMP-f00d"
LIVING = FakeAtvConfig("Living Room", "192.0.2.40", identifier="ATV-LIVING")
NO_COMPANION = FakeAtvConfig("Den", "192.0.2.44", identifier="ATV-DEN", companion=False)


class FakeService:
    def __init__(self) -> None:
        self.reconciles: list[frozenset[str]] = []

    def reconcile(self, restart: frozenset[str] = frozenset()) -> None:
        self.reconciles.append(restart)


class Rig:
    def __init__(self, tmp_path, devices=(LIVING, NO_COMPANION)) -> None:
        self.clock = FakeClock(START)
        self.gate = PairingGate(self.clock, token=iter(f"session-{i}" for i in range(100)).__next__)
        self.fake = FakePyatv(list(devices))
        self.store = AppleTvStore(tmp_path)
        self.service = FakeService()
        boundary = PyatvAppleTvs(scan=self.fake.scan, pair=self.fake.pair, connect=self.fake.connect,
                                 environ={}, timeout=1)
        self.setup = AppleTvSetup(self.gate, boundary, self.store, self.service)
        self.tmp_path = tmp_path

    async def __aenter__(self) -> "Rig":
        return self

    async def __aexit__(self, *exc) -> None:
        await self.setup.close()
        await self.gate.close()

    async def code(self, device="ATV-LIVING", protocol="airplay", session_id=None, creds=AIR) -> str:
        self.fake.finish_script.append(creds)
        return await self.setup.start_pair(device, protocol, session_id)

    def creds_bytes(self, device_id="living-room") -> bytes:
        return (self.tmp_path / CREDS_DIR / f"{device_id}.json").read_bytes()


async def test_a_full_two_code_add_saves_both_and_reconnects(tmp_path):
    async with Rig(tmp_path) as rig:
        found = await rig.setup.discover()
        assert [(f.id, f.added) for f in found] == [("ATV-DEN", False), ("ATV-LIVING", False)]
        sid = await rig.code()
        assert rig.fake.handlers[-1].protocol == Protocol.AirPlay
        assert await rig.setup.finish(sid, "1234") == {"done": False, "next": "companion", "device_id": None}
        assert rig.store.library.devices == ()  # nothing is written until the last code
        assert await rig.code(protocol="companion", session_id=sid, creds=COMP) == sid
        assert rig.fake.handlers[-1].protocol == Protocol.Companion and rig.fake.handlers[-2].closed
        assert await rig.setup.finish(sid, "1234") == {"done": True, "next": None, "device_id": "living-room"}
        device = rig.store.library.get("living-room")
        assert (device.name, device.address, device.paired.airplay, device.paired.companion) == (
            "Living Room", "192.0.2.40", True, True)
        creds = rig.store.creds("living-room")
        assert (creds.airplay.reveal(), creds.companion.reveal()) == (AIR, COMP)
        assert rig.service.reconciles == [frozenset({"living-room"})]
        assert rig.gate.holder is None
        assert [f.added for f in await rig.setup.discover()] == [False, True]


async def test_skip_saves_airplay_only(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()
        sid = await rig.code()
        await rig.setup.finish(sid, "1234")
        assert await rig.setup.skip(sid) == {"done": True, "next": None, "device_id": "living-room"}
        assert rig.store.library.get("living-room").paired.companion is False
        assert rig.store.creds("living-room").companion is None


async def test_a_device_without_companion_is_done_after_the_first_code(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()
        sid = await rig.code("ATV-DEN")
        assert await rig.setup.finish(sid, "1234") == {"done": True, "next": None, "device_id": "den"}


async def test_a_wrong_second_code_keeps_the_first_pending(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()
        sid = await rig.code()
        await rig.setup.finish(sid, "1234")
        await rig.setup.start_pair("ATV-LIVING", "companion", sid)
        with pytest.raises(AppleTvSetupError) as err:
            await rig.setup.finish(sid, "9999")
        assert err.value.code == "pin_mismatch"
        await rig.code(protocol="companion", session_id=sid, creds=COMP)  # "Show a new code"
        assert (await rig.setup.finish(sid, "1234"))["done"]
        assert rig.store.creds("living-room").airplay.reveal() == AIR


async def test_cancel_during_a_repair_keeps_the_old_credentials_byte_identical(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()
        sid = await rig.code()
        await rig.setup.finish(sid, "1234")
        await rig.code(protocol="companion", session_id=sid, creds=COMP)
        await rig.setup.finish(sid, "1234")
        before = rig.creds_bytes()
        sid = await rig.code("living-room", creds="NEW-AIR")  # Re-pair by library id
        await rig.setup.finish(sid, "1234")
        await rig.setup.cancel()
        assert rig.creds_bytes() == before and rig.gate.holder is None


async def test_a_repair_replaces_the_credentials_in_place(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()
        sid = await rig.code()
        await rig.setup.finish(sid, "1234")
        await rig.setup.skip(sid)
        sid = await rig.code("living-room", creds="NEW-AIR")
        await rig.setup.finish(sid, "1234")
        await rig.code("living-room", "companion", sid, creds="NEW-COMP")
        assert (await rig.setup.finish(sid, "1234"))["device_id"] == "living-room"
        creds = rig.store.creds("living-room")
        assert (creds.airplay.reveal(), creds.companion.reveal()) == ("NEW-AIR", "NEW-COMP")
        assert [d.id for d in rig.store.library.devices] == ["living-room"]


async def test_skipping_code_two_on_a_repair_keeps_the_old_app_list_pairing(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()
        sid = await rig.code()
        await rig.setup.finish(sid, "1234")
        await rig.code(protocol="companion", session_id=sid, creds=COMP)
        await rig.setup.finish(sid, "1234")
        sid = await rig.code("living-room", creds="NEW-AIR")
        await rig.setup.finish(sid, "1234")
        await rig.setup.skip(sid)
        creds = rig.store.creds("living-room")
        assert (creds.airplay.reveal(), creds.companion.reveal()) == ("NEW-AIR", COMP)
        assert rig.store.library.get("living-room").paired.companion


async def test_pair_app_list_pairs_companion_alone(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()
        sid = await rig.code()
        await rig.setup.finish(sid, "1234")
        await rig.setup.skip(sid)
        sid = await rig.code("living-room", "companion", creds=COMP)
        assert rig.fake.handlers[-1].protocol == Protocol.Companion
        assert await rig.setup.finish(sid, "1234") == {"done": True, "next": None, "device_id": "living-room"}
        creds = rig.store.creds("living-room")
        assert (creds.airplay.reveal(), creds.companion.reveal()) == (AIR, COMP)
        assert rig.store.library.get("living-room").paired.companion
        assert rig.service.reconciles[-1] == frozenset({"living-room"})


async def test_busy_while_the_receiver_holds_the_gate_and_the_reverse(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()

        async def never(_lease):
            return None

        lease = rig.gate.acquire("receiver", never)
        with pytest.raises(AppleTvSetupError) as err:
            await rig.code()
        assert err.value.code == "busy" and rig.fake.begins == 0
        with pytest.raises(AppleTvSetupError) as err:
            await rig.setup.finish(lease.id, "1234")
        assert err.value.code == "busy"
        rig.gate.release(lease)
        await rig.code()
        assert rig.gate.holder.owner == "apple_tv"


async def test_expiry_closes_the_handle_and_writes_nothing(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()
        sid = await rig.code()
        await rig.setup.finish(sid, "1234")
        await rig.clock.advance(121)
        assert rig.fake.handlers[-1].closed and rig.gate.holder is None
        with pytest.raises(AppleTvSetupError) as err:
            await rig.setup.skip(sid)
        assert err.value.code == "expired"
        assert rig.store.library.devices == ()


async def test_each_step_renews_the_session(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()
        sid = await rig.code()
        await rig.clock.advance(100)
        await rig.setup.finish(sid, "1234")
        await rig.clock.advance(100)
        assert rig.gate.holder is not None


@pytest.mark.parametrize(("device", "protocol", "code"), [
    ("ATV-NOPE", "airplay", "not_found"),
    ("ATV-LIVING", "dmap", "bad_protocol"),
    ("ATV-LIVING", "companion", "not_paired"),  # Pair app list needs the device added first
])
async def test_bad_starts_are_refused_before_anything_pairs(tmp_path, device, protocol, code):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()
        with pytest.raises(AppleTvSetupError) as err:
            await rig.setup.start_pair(device, protocol)
        assert err.value.code == code and rig.gate.holder is None and rig.fake.begins == 0


async def test_a_sixth_apple_tv_is_too_many_before_a_code_shows(tmp_path):
    async with Rig(tmp_path) as rig:
        for i in range(MAX_DEVICES):
            rig.store.save_device(AppleTv.model_validate({
                "id": f"tv-{i}", "name": f"TV {i}", "identifiers": [f"ID-{i}"], "address": "192.0.2.9",
                "paired": {"airplay": True, "companion": False}}), AppleTvCreds(Credentials("x")))
        await rig.setup.discover()
        with pytest.raises(AppleTvSetupError) as err:
            await rig.setup.start_pair("ATV-LIVING", "airplay")
        assert err.value.code == "too_many" and rig.gate.holder is None


async def test_steps_out_of_order_are_refused(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()
        sid = await rig.code()
        with pytest.raises(AppleTvSetupError) as err:
            await rig.setup.skip(sid)  # code 1 not accepted yet
        assert err.value.code == "wrong_step"
        with pytest.raises(AppleTvSetupError) as err:
            await rig.setup.start_pair("ATV-DEN", "airplay", sid)  # another device mid-session
        assert err.value.code == "busy"
        with pytest.raises(AppleTvSetupError) as err:
            await rig.setup.start_pair("ATV-LIVING", "companion", sid)  # code 2 before code 1
        assert err.value.code == "wrong_step"
        with pytest.raises(AppleTvSetupError) as err:
            await rig.setup.finish(sid, "12a4")
        assert err.value.code == "bad_pin"


async def test_an_unreachable_device_frees_the_gate(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()
        rig.fake.devices = []
        with pytest.raises(AppleTvSetupError) as err:
            await rig.setup.start_pair("ATV-LIVING", "airplay")
        assert err.value.code == "unreachable" and rig.gate.holder is None


async def test_a_failed_save_keeps_nothing_and_frees_the_gate(tmp_path):
    async with Rig(tmp_path) as rig:
        await rig.setup.discover()
        sid = await rig.code("ATV-DEN")

        def broken(*_a, **_k):
            raise OSError(28, "No space left")

        rig.store.save_device = broken
        with pytest.raises(AppleTvSetupError) as err:
            await rig.setup.finish(sid, "1234")
        assert err.value.code == "save_failed" and rig.gate.holder is None and rig.service.reconciles == []


async def test_scan_finds_an_apple_tv_by_address(tmp_path):
    async with Rig(tmp_path) as rig:
        found = await rig.setup.scan("192.0.2.40")
        assert found.id == "ATV-LIVING"
        assert await rig.setup.scan("192.0.2.99") is None
        await rig.code()


async def test_nothing_about_the_credentials_reaches_the_logs(tmp_path, caplog):
    async with Rig(tmp_path) as rig:
        with caplog.at_level(logging.DEBUG):
            await rig.setup.discover()
            sid = await rig.code()
            await rig.setup.finish(sid, "1234")
            await rig.code(protocol="companion", session_id=sid, creds=COMP)
            await rig.setup.finish(sid, "1234")
        assert AIR not in caplog.text and COMP not in caplog.text and sid not in caplog.text
        await settle()
