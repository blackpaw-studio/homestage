"""Protocol-agnostic PIN pairing: the receiver wizard pairs AirPlay, Add Apple TV pairs AirPlay and Companion."""

from __future__ import annotations

import pytest
from pyatv.const import Protocol

from director.pyatv_pairing import PairingFailed, open_pairing
from tests.fakes import FakePyatv, FakeScanConfig

SENTINEL = "SENTINEL-SECRET-0b1d"
DEN = FakeScanConfig("Den", "192.0.2.40", "AppleTV14,1", identifier="AA:BB:CC:DD:EE:03")


@pytest.mark.parametrize("protocol", [Protocol.AirPlay, Protocol.Companion])
async def test_the_protocol_reaches_pair_and_the_pin_returns_redacted_credentials(protocol):
    fake = FakePyatv([DEN], credentials=SENTINEL)
    handle = open_pairing(fake.pair, lambda: DEN, protocol)
    await handle.begin()
    assert fake.handlers[-1].protocol == protocol and fake.handlers[-1].config is DEN
    creds = await handle.finish("1234")
    assert creds.reveal() == SENTINEL and SENTINEL not in repr(creds) + str(creds) + repr(handle)


async def test_the_config_is_built_fresh_for_each_begin():
    fake = FakePyatv([DEN])
    built = []
    handle = open_pairing(fake.pair, lambda: built.append(1) or DEN, Protocol.Companion)
    await handle.begin()
    await handle.begin()
    assert len(built) == 2 and fake.handlers[0].closed


async def test_a_wrong_pin_is_pin_mismatch():
    fake = FakePyatv([DEN])
    handle = open_pairing(fake.pair, lambda: DEN, Protocol.Companion)
    await handle.begin()
    with pytest.raises(PairingFailed) as err:
        await handle.finish("9999")
    assert err.value.kind == "pin_mismatch"
