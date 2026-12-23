"""Which weather alert an activity is on, and when it moves to the next: keyed by the alert, not its place."""

from __future__ import annotations

import threading
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from director.activities.alert_rotation import AlertRotation
from director.activities.alerts import Alert
from tests.fakes import SignallingLock, race

WALL = datetime(2026, 12, 9, 2, 14, tzinfo=timezone.utc)
EVERY = 10.0
ID = "weather-alerts"


def alert(event: str, severity: str = "Moderate", age_h: int = 1, id: str | None = None) -> Alert:
    return Alert(id or event, event, severity, None, WALL - timedelta(hours=age_h), WALL + timedelta(hours=9), None)


FLOOD = alert("Flood Warning", "Severe")
WIND = alert("Wind Advisory", age_h=1)
FOG = alert("Fog Advisory", age_h=2)
FROST = alert("Frost Advisory", "Minor")
TORNADO = alert("Tornado Warning", "Extreme")


class Mono:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def rotation(mono: Mono) -> AlertRotation:
    return AlertRotation(mono, lambda: EVERY)


def watch(rot: AlertRotation, mono: Mono, t: float, *alerts: Alert, id: str = ID) -> str:
    mono.t = t
    return rot.pick(id, alerts, WALL).shown.event.split()[0]


def test_each_alert_gets_the_same_dwell_in_order_and_the_loop_wraps() -> None:
    mono = Mono()
    rot = rotation(mono)
    seen = [watch(rot, mono, t, FOG, WIND, FLOOD) for t in (0, 9.9, 10, 19.9, 20, 30, 40)]
    assert seen == ["Flood", "Flood", "Wind", "Wind", "Fog", "Flood", "Wind"]


def test_the_turn_says_where_in_the_order_the_alert_is() -> None:
    mono = Mono()
    rot = rotation(mono)
    rot.pick(ID, (FOG, WIND, FLOOD), WALL)
    mono.t = 10.0
    turn = rot.pick(ID, (FOG, WIND, FLOOD), WALL)
    assert (turn.at, turn.alerts) == (1, (FLOOD, WIND, FOG))


def test_a_poll_with_the_same_alerts_reordered_or_reissued_neither_restarts_nor_skips() -> None:
    mono = Mono()
    rot = rotation(mono)
    assert watch(rot, mono, 0, FLOOD, WIND, FOG) == "Flood"
    assert watch(rot, mono, 10, FOG, FLOOD, WIND) == "Wind"
    reissued = tuple(alert(a.event, a.severity, age_h=h, id=f"{a.id}-2") for a, h in ((FOG, 2), (WIND, 1), (FLOOD, 1)))
    assert watch(rot, mono, 14, *reissued) == "Wind"
    assert rot.due(ID, WALL) == 6.0
    assert watch(rot, mono, 20, *reissued) == "Fog"


def test_a_newcomer_more_severe_than_all_shows_at_once_with_a_full_dwell() -> None:
    mono = Mono()
    rot = rotation(mono)
    watch(rot, mono, 0, FLOOD, WIND)
    watch(rot, mono, 10, FLOOD, WIND)
    assert watch(rot, mono, 14, FLOOD, WIND, TORNADO) == "Tornado"
    assert rot.due(ID, WALL) == EVERY
    assert watch(rot, mono, 24, FLOOD, WIND, TORNADO) == "Flood"


def test_a_more_severe_alert_replacing_one_in_the_same_poll_must_outrank_the_departed_too() -> None:
    mono = Mono()
    rot = rotation(mono)
    watch(rot, mono, 0, FLOOD, WIND, FOG)
    watch(rot, mono, 10, FLOOD, WIND, FOG)  # on Wind
    other = alert("Surge Warning", "Severe", age_h=3)
    assert watch(rot, mono, 14, other, WIND, FOG) == "Wind"  # no more severe than the Flood that just left


def test_an_equal_or_lesser_newcomer_joins_in_place_without_touching_the_timer() -> None:
    mono = Mono()
    rot = rotation(mono)
    watch(rot, mono, 0, FLOOD, FOG)
    for newcomer in (alert("Surge Warning", "Severe", age_h=0), FROST):
        assert watch(rot, mono, 4, FLOOD, FOG, newcomer) == "Flood"
        assert rot.due(ID, WALL) == 6.0
    assert watch(rot, mono, 10, FLOOD, FOG, FROST) == "Fog"
    assert watch(rot, mono, 20, FLOOD, FOG, FROST) == "Frost"


def test_the_alert_on_screen_ending_brings_the_next_one_in_even_from_the_last_place() -> None:
    mono = Mono()
    rot = rotation(mono)
    watch(rot, mono, 0, FLOOD, WIND, FOG)
    watch(rot, mono, 10, FLOOD, WIND, FOG)
    assert watch(rot, mono, 12, FLOOD, FOG) == "Fog"
    assert rot.due(ID, WALL) == EVERY
    last = Mono()
    other = rotation(last)
    watch(other, last, 0, FLOOD, WIND, FOG)
    watch(other, last, 20, FLOOD, WIND, FOG)  # on Fog, the last
    assert watch(other, last, 21, FLOOD, WIND) == "Flood"


def test_one_alert_never_rotates_and_a_second_waits_a_full_dwell() -> None:
    mono = Mono()
    rot = rotation(mono)
    assert [watch(rot, mono, t, WIND) for t in (0, 10, 100)] == ["Wind"] * 3
    assert rot.due(ID, WALL) is None
    assert watch(rot, mono, 105, WIND, FOG) == "Wind"
    assert rot.due(ID, WALL) == EVERY


def test_down_to_one_alert_the_rotation_stops() -> None:
    mono = Mono()
    rot = rotation(mono)
    watch(rot, mono, 0, FLOOD, WIND)
    assert watch(rot, mono, 4, WIND) == "Wind"
    assert rot.due(ID, WALL) is None


def test_no_alerts_is_no_turn() -> None:
    rot = rotation(Mono())
    assert rot.pick(ID, (), WALL) is None and rot.due(ID, WALL) is None


def test_an_activity_that_went_away_starts_from_the_top_when_it_returns() -> None:
    mono = Mono()
    rot = rotation(mono)
    watch(rot, mono, 0, FLOOD, WIND)
    watch(rot, mono, 10, FLOOD, WIND)
    rot.keep(())
    assert watch(rot, mono, 12, FLOOD, WIND) == "Flood"
    assert rot.due(ID, WALL) == EVERY


def test_each_activity_keeps_its_own_place() -> None:
    mono = Mono()
    rot = rotation(mono)
    watch(rot, mono, 0, FLOOD, WIND, id="a")
    watch(rot, mono, 7, FLOOD, WIND, id="b")
    assert watch(rot, mono, 10, FLOOD, WIND, id="a") == "Wind"
    assert watch(rot, mono, 10, FLOOD, WIND, id="b") == "Flood"
    rot.keep(("b",))
    assert watch(rot, mono, 11, FLOOD, WIND, id="a") == "Flood"
    assert watch(rot, mono, 17, FLOOD, WIND, id="b") == "Wind"


def updated(a: Alert, **changes) -> Alert:
    """`a` as NWS reissues it with something changed: a new identity, the same event."""
    return replace(a, id=f"{a.id}-update", **changes)


LATER = WALL + timedelta(hours=12)


def test_the_alert_on_show_being_extended_stays_for_the_rest_of_its_dwell() -> None:
    mono = Mono()
    rot = rotation(mono)
    watch(rot, mono, 0, FLOOD, WIND, FOG)
    before = rot.pick(ID, (FLOOD, WIND, FOG), WALL)
    longer = updated(FLOOD, ends=LATER)
    mono.t = 4.0
    after = rot.pick(ID, (longer, WIND, FOG), WALL)
    assert after.shown == longer and after.key == before.key
    assert rot.due(ID, WALL) == 6.0
    assert watch(rot, mono, 10, longer, WIND, FOG) == "Wind"


def test_an_update_that_moves_an_alert_in_the_order_keeps_it_on_screen() -> None:
    mono = Mono()
    rot = rotation(mono)
    watch(rot, mono, 0, FLOOD, WIND, FOG)
    watch(rot, mono, 10, FLOOD, WIND, FOG)  # on Wind
    older = updated(WIND, onset=WALL - timedelta(hours=5))  # now after Fog
    assert watch(rot, mono, 14, FLOOD, older, FOG) == "Wind"
    assert rot.due(ID, WALL) == 6.0
    assert watch(rot, mono, 20, FLOOD, older, FOG) == "Flood"  # it was last by then


def test_an_alert_off_screen_being_updated_leaves_the_rotation_alone() -> None:
    mono = Mono()
    rot = rotation(mono)
    watch(rot, mono, 0, FLOOD, WIND, FOG)
    longer = updated(FOG, ends=LATER)
    assert watch(rot, mono, 4, FLOOD, WIND, longer) == "Flood"
    assert rot.due(ID, WALL) == 6.0
    assert [watch(rot, mono, t, FLOOD, WIND, longer) for t in (10, 20)] == ["Wind", "Fog"]


def test_the_alert_on_show_upgraded_above_the_rest_stays_without_a_new_dwell() -> None:
    mono = Mono()
    rot = rotation(mono)
    watch(rot, mono, 0, FLOOD, WIND)
    watch(rot, mono, 10, FLOOD, WIND)  # on Wind
    worse = updated(WIND, severity="Extreme")
    assert watch(rot, mono, 14, FLOOD, worse) == "Wind"
    assert rot.due(ID, WALL) == 6.0


def test_an_alert_off_screen_upgraded_above_the_rest_shows_at_once() -> None:
    mono = Mono()
    rot = rotation(mono)
    watch(rot, mono, 0, FLOOD, WIND)
    worse = updated(WIND, severity="Extreme")
    assert watch(rot, mono, 4, FLOOD, worse) == "Wind"
    assert rot.due(ID, WALL) == EVERY
    assert watch(rot, mono, 14, FLOOD, worse) == "Flood"


def test_two_alerts_of_one_event_both_replaced_show_the_first_of_the_new_ones() -> None:
    mono = Mono()
    rot = rotation(mono)
    watch(rot, mono, 0, WIND, alert("Wind Advisory", age_h=3, id="w2"))
    new = (updated(WIND, ends=LATER), alert("Wind Advisory", age_h=4, id="w3"))
    mono.t = 4.0
    turn = rot.pick(ID, new, WALL)
    assert turn.shown == new[0] and rot.due(ID, WALL) == EVERY


def test_an_alert_and_the_update_of_it_side_by_side_take_separate_turns() -> None:
    mono = Mono()
    rot = rotation(mono)
    watch(rot, mono, 0, WIND, FOG)
    longer = updated(WIND, ends=LATER)
    watch(rot, mono, 2, longer, FOG)  # the update stands in for the original
    keys = []
    for t in (4, 10, 20):
        mono.t = t
        keys.append(rot.pick(ID, (longer, WIND, FOG), WALL).key)
    assert len(set(keys)) == 3


def test_without_a_steady_clock_the_wall_time_drives_it() -> None:
    rot = AlertRotation(None, lambda: EVERY)
    assert rot.pick(ID, (FLOOD, WIND), WALL).shown is FLOOD
    assert rot.pick(ID, (FLOOD, WIND), WALL + timedelta(seconds=10)).shown is WIND


def test_pick_is_atomic_across_threads() -> None:
    a_inside, release_a, progress = threading.Event(), threading.Event(), threading.Event()
    times = {"MainThread": 0.0, "A": 5.0, "B": 15.0}

    def monotonic() -> float:
        name = threading.current_thread().name
        if name == "A":
            a_inside.set()
            release_a.wait(5.0)
        return times[name]

    rot = AlertRotation(monotonic, lambda: EVERY, lock=SignallingLock(progress))
    pick = lambda: rot.pick(ID, (FLOOD, WIND), WALL)
    pick()  # Flood from 0, rotating
    race(pick, pick, a_inside, release_a, progress)
    times["MainThread"] = 15.0
    # B, at 15, moved on to Wind from 10, so it next rotates at 20. A's stale write would put it back to Flood from 0.
    assert rot.due(ID, WALL) == 5.0
