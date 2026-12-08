"""The director's one pairing gate, shared by the receiver wizard and Add Apple TV."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest

from director.pairing_gate import GateError, PairingGate
from tests.fakes import FakeClock, settle

START = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)


def make_gate(ttl_s: float = 120) -> tuple[PairingGate, FakeClock]:
    clock = FakeClock(START)
    return PairingGate(clock, ttl_s=ttl_s, token=iter(f"lease-{i}" for i in range(100)).__next__), clock


class Expiries:
    """An owner's on_expire: takes its own lock, then asks the gate whether the lease really expired."""

    def __init__(self, gate: PairingGate) -> None:
        self.gate = gate
        self.lock = asyncio.Lock()
        self.expired: list[str] = []

    async def __call__(self, lease) -> None:
        async with self.lock:
            if self.gate.expire(lease):
                self.expired.append(lease.id)


async def test_a_second_acquire_is_busy_until_the_first_is_released():
    gate, _ = make_gate()
    lease = gate.acquire("receiver", Expiries(gate))
    with pytest.raises(GateError) as err:
        gate.acquire("apple_tv", Expiries(gate))
    assert err.value.code == "busy"
    gate.release(lease)
    assert gate.acquire("apple_tv", Expiries(gate)).owner == "apple_tv"
    await gate.close()


async def test_get_checks_the_id_and_the_owner():
    gate, _ = make_gate()
    lease = gate.acquire("receiver", Expiries(gate))
    assert gate.get(lease.id, "receiver") is lease
    with pytest.raises(GateError) as err:
        gate.get("lease-99", "receiver")
    assert err.value.code == "no_session"
    with pytest.raises(GateError) as err:
        gate.get(lease.id, "apple_tv")  # another flow's session is not yours to drive
    assert err.value.code == "busy"
    gate.release(lease)
    with pytest.raises(GateError) as err:
        gate.get(lease.id, "receiver")
    assert err.value.code == "no_session"
    await gate.close()


async def test_expiry_calls_on_expire_once_and_remembers_the_id():
    gate, clock = make_gate()
    owner = Expiries(gate)
    lease = gate.acquire("apple_tv", owner)
    gate.touch(lease)
    await clock.advance(119)
    assert gate.holder is lease and owner.expired == []
    await clock.advance(2)
    assert owner.expired == [lease.id] and gate.holder is None
    await clock.advance(500)
    assert owner.expired == [lease.id]
    with pytest.raises(GateError) as err:
        gate.get(lease.id, "apple_tv")
    assert err.value.code == "expired"
    await gate.close()


async def test_touch_renews_the_deadline_and_takes_a_longer_ttl():
    gate, clock = make_gate()
    owner = Expiries(gate)
    lease = gate.acquire("receiver", owner)
    gate.touch(lease)
    await clock.advance(100)
    gate.touch(lease)
    await clock.advance(100)
    assert owner.expired == []
    gate.touch(lease, ttl_s=600)
    await clock.advance(599)
    assert owner.expired == []
    await clock.advance(2)
    assert owner.expired == [lease.id]
    await gate.close()


async def test_a_renewal_while_on_expire_waits_for_the_owner_lock_keeps_the_lease():
    gate, clock = make_gate()
    owner = Expiries(gate)
    lease = gate.acquire("receiver", owner)
    gate.touch(lease)
    async with owner.lock:  # a step is in flight when the deadline passes
        await clock.advance(125)
        gate.touch(lease)
    await settle()
    assert owner.expired == [] and gate.holder is lease
    await clock.advance(121)
    assert owner.expired == [lease.id]
    await gate.close()


async def test_release_stops_the_expiry_and_a_new_lease_gets_a_new_id():
    gate, clock = make_gate()
    owner = Expiries(gate)
    first = gate.acquire("receiver", owner)
    gate.touch(first)
    gate.release(first)
    gate.release(first)  # idempotent
    second = gate.acquire("apple_tv", owner)
    assert second.id != first.id
    await clock.advance(1000)
    assert owner.expired == []  # never touched: no deadline yet
    await gate.close()


async def test_close_leaves_no_pending_tasks():
    gate, _ = make_gate()
    lease = gate.acquire("receiver", Expiries(gate))
    gate.touch(lease)
    await gate.close()
    await settle()
    others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    assert others == []
