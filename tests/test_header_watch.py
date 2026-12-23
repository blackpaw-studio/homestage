"""The header watch wakes for the compact's rotation on the injected clock, with nothing else happening."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import MappingProxyType

import pytest

from director.activities.alert_rotation import AlertRotation
from director.activities.board import ActivityBoard
from director.activities.model import Activity
from director.activities.rotation import CompactRotation
from director.card.header.renderer import HeaderedRenderer
from director.card.header.source import ActivityHeader
from director.card.header.watch import HeaderWatch
from director.ha import EntityData
from tests.fakes import FakeClock, settle
from tests.test_header_island import TZ, Ha, cover

START = datetime(2026, 12, 9, 2, 14, 5, tzinfo=timezone.utc)
EVERY = 10.0
TOLERANCE_S = 0.01  # a wake lands a hair after its deadline, never before


def text(id: str) -> Activity:
    entity = f"binary_sensor.{id}"
    return Activity(id=id, name=id, enabled=True, entity=entity,
                    template={"type": "text", "title": id.title(), "subtitle": "state", "symbol": "bell"},
                    active_when={"type": "ha_state", "entity_id": entity, "match": {"equals": "open"},
                                 "hold_after_min": 5, "max_min": None})


class Rig:
    def __init__(self, *open_: str, ids=("a", "b", "c", "d"), headers: int = 1) -> None:
        self.clock = FakeClock(START)
        self.ha = Ha(**{f"binary_sensor__{i}": cover("open" if i in open_ else "closed") for i in ids})
        self.board = ActivityBoard(lambda: tuple(text(i) for i in ids), self.ha)
        self.rotation = CompactRotation(self.clock.monotonic, lambda: EVERY)
        self.calls: list[tuple[float, bool]] = []
        self.renderers = [HeaderedRenderer(None, ActivityHeader(TZ, self.board, rotation=self.rotation), self.clock)
                          for _ in range(headers)]
        self.watches = [HeaderWatch(r, self.clock, lambda urgent: self.calls.append((self.clock.monotonic(), urgent)))
                        for r in self.renderers]

    def start(self) -> None:
        for w in self.watches:
            w.start()

    def stop(self) -> None:
        for w in self.watches:
            w.stop()

    def change(self, id: str, state: str) -> None:
        self.ha.data[f"binary_sensor.{id}"] = cover(state)
        for listener in list(self.ha.listeners):
            listener()

    def compacts(self) -> list[str | None]:
        keys = [r.header_key(self.clock.now()) for r in self.renderers]
        return [None if k.compact is None else k.compact.activity.id for k in keys]


def times(calls) -> list[float]:
    return [t for t, _ in calls]


async def test_three_active_wake_the_header_as_the_compact_rotates() -> None:
    rig = Rig("a", "b", "c")
    rig.start()
    try:
        await rig.clock.advance(25)
        assert [u for _, u in rig.calls] == [True, True]
        assert times(rig.calls) == pytest.approx([10.0, 20.0], abs=TOLERANCE_S)
        assert rig.compacts() == ["b"]  # b, then c at 10, then b again at 20
    finally:
        rig.stop()


async def test_one_active_never_wakes_the_header() -> None:
    rig = Rig("a")
    rig.start()
    try:
        await rig.clock.advance(60)
        assert rig.calls == []
    finally:
        rig.stop()


async def test_two_active_never_wake_the_header_either() -> None:
    rig = Rig("a", "b")
    rig.start()
    try:
        await rig.clock.advance(60)
        assert rig.calls == []
    finally:
        rig.stop()


async def test_stopping_cancels_the_wake() -> None:
    rig = Rig("a", "b", "c")
    rig.start()
    rig.stop()
    await rig.clock.advance(30)
    await settle()
    assert rig.calls == [] and rig.clock._sleepers == []


async def test_a_change_of_compact_restarts_the_timer() -> None:
    rig = Rig("a", "b", "c", "d")
    rig.start()
    try:
        await rig.clock.advance(5)
        rig.change("b", "closed")  # the compact goes: c takes over, and its 10 s start now
        await rig.clock.advance(12)
        assert times(rig.calls) == pytest.approx([5.0, 15.0], abs=TOLERANCE_S)
        assert rig.compacts() == ["d"]
    finally:
        rig.stop()


async def test_two_headers_sharing_one_rotation_always_show_the_same_compact() -> None:
    rig = Rig("a", "b", "c", headers=2)
    rig.start()
    try:
        for _ in range(5):
            await rig.clock.advance(7)
            assert len(set(rig.compacts())) == 1
        assert len(rig.calls) == 2 * 3  # each feed woke for each of the three rotations in 35 s
    finally:
        rig.stop()


# ---- weather alerts taking turns ---------------------------------------------------------------------------------

ALERTS = Activity(id="alerts", name="Alerts", enabled=True, entity="nws.alerts",
                  template={"type": "alert", "min_severity": "Moderate"})


def nws(event: str, severity: str = "Moderate", ends_s: float = 3600) -> dict:
    return {"id": event, "event": event, "severity": severity, "headline": None, "onset": None,
            "ends": (START + timedelta(seconds=ends_s)).isoformat(), "sent": None}


class AlertRig:
    """One board with an alert activity, and headers that share both rotations: each `(activities, templates)`."""

    def __init__(self, *alerts: dict, views: tuple = (None,), activities: tuple = (ALERTS,)) -> None:
        self.clock = FakeClock(START)
        self.ha = Ha(nws__alerts=EntityData("1", MappingProxyType({"alerts": list(alerts)})),
                     binary_sensor__a=cover("open"))
        self.board = ActivityBoard(lambda: activities, self.ha)
        compact = CompactRotation(self.clock.monotonic, lambda: EVERY)
        turns = AlertRotation(self.clock.monotonic, lambda: EVERY)
        self.renderers = [HeaderedRenderer(None, ActivityHeader(TZ, self.board, rotation=compact, alerts=turns,
                                                                templates=templates), self.clock)
                          for templates in views]
        self.calls: list[tuple[float, bool]] = []
        self.watches = [HeaderWatch(r, self.clock, lambda urgent: self.calls.append((self.clock.monotonic(), urgent)))
                        for r in self.renderers]

    start, stop = Rig.start, Rig.stop

    def showing(self, view: int = 0) -> str:
        turn = self.renderers[view].header_key(self.clock.now()).alert
        return turn.shown.event


async def test_several_alerts_wake_the_header_urgently_at_each_dwell() -> None:
    rig = AlertRig(nws("Flood", "Severe"), nws("Wind"))
    rig.start()
    try:
        assert rig.showing() == "Flood"
        await rig.clock.advance(15)
        assert rig.showing() == "Wind"
        await rig.clock.advance(10)
        assert rig.showing() == "Flood"
        assert [u for _, u in rig.calls] == [True, True]
        assert times(rig.calls) == pytest.approx([10.0, 20.0], abs=TOLERANCE_S)
    finally:
        rig.stop()


async def test_one_alert_never_wakes_the_header() -> None:
    rig = AlertRig(nws("Flood", "Severe"))
    rig.start()
    try:
        await rig.clock.advance(60)
        assert rig.calls == []
    finally:
        rig.stop()


async def test_the_alert_on_show_ending_wakes_the_header_with_no_poll() -> None:
    rig = AlertRig(nws("Flood", "Severe", ends_s=4), nws("Wind"))
    rig.start()
    try:
        await rig.clock.advance(30)
        assert [u for _, u in rig.calls] == [True] and times(rig.calls) == pytest.approx([4.0], abs=TOLERANCE_S)
        assert rig.showing() == "Wind"
    finally:
        rig.stop()


async def test_two_headers_always_show_the_same_alert() -> None:
    rig = AlertRig(nws("Flood", "Severe"), nws("Wind"), nws("Fog"), views=(None, None))
    rig.start()
    try:
        for _ in range(5):
            await rig.clock.advance(7)
            assert rig.showing(0) == rig.showing(1)
        assert len(rig.calls) == 2 * 3
    finally:
        rig.stop()


async def test_a_header_with_the_alert_as_its_pill_does_not_disturb_the_one_showing_it_in_the_island() -> None:
    """Both boards' views share the rotations: one draws only alerts, the other has the alert beside a text island."""
    rig = AlertRig(nws("Flood", "Severe"), nws("Wind"), views=(frozenset({"alert"}), None),
                   activities=(text("a"), ALERTS))
    rig.start()
    try:
        await rig.clock.advance(5)
        pill = rig.renderers[1].header_key(rig.clock.now())
        assert pill.compact.activity.id == "alerts" and pill.alert is None
        await rig.clock.advance(7)
        rig.renderers[1].header_key(rig.clock.now())
        assert rig.showing(0) == "Wind"
    finally:
        rig.stop()
