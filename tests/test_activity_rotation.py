"""The compact slot's rotation: which later active activity sits beside the island, and when it next changes."""

from __future__ import annotations

from datetime import datetime, timezone

from director.activities.rotation import CompactRotation, RotationState, advance, due

ORDER = ("a", "b", "c", "d", "e")
EVERY = 10.0
WALL = datetime(2026, 12, 9, 2, 14, tzinfo=timezone.utc)


def run(state: RotationState, candidates: tuple[str, ...], now: float, order=ORDER) -> RotationState:
    return advance(state, candidates, order, now, EVERY)


START = RotationState(None, 0.0)


def test_the_first_compact_is_the_first_candidate_and_its_timer_starts_now() -> None:
    assert run(START, ("b", "c", "d"), 3.0) == RotationState("b", 3.0, True)


def test_the_compact_advances_every_interval_and_wraps_round() -> None:
    state = run(START, ("b", "c", "d"), 0.0)
    shown = []
    for now in (9.9, 10.0, 19.9, 20.0, 30.0, 40.0):
        state = run(state, ("b", "c", "d"), now)
        shown.append(state.compact)
    assert shown == ["b", "c", "c", "d", "b", "c"]


def test_a_late_look_catches_up_by_whole_steps_without_drifting() -> None:
    state = run(run(START, ("b", "c", "d", "e"), 0.0), ("b", "c", "d", "e"), 35.0)
    assert state == RotationState("e", 30.0, True)


def test_when_the_set_changes_the_current_compact_stays_and_its_timer_runs_on() -> None:
    state = run(run(START, ("b", "c"), 0.0), ("b", "c"), 10.0)  # c since 10
    assert run(state, ("b", "c", "d"), 14.0) == RotationState("c", 10.0, True)


def test_when_the_compact_leaves_the_next_candidate_after_its_place_in_the_list_takes_over() -> None:
    state = RotationState("c", 0.0)
    assert run(state, ("b", "d", "e"), 4.0) == RotationState("d", 4.0, True)
    assert run(RotationState("e", 0.0), ("b", "c"), 4.0) == RotationState("b", 4.0, True)  # wraps round


def test_a_compact_that_left_the_list_entirely_gives_way_to_the_first_candidate() -> None:
    assert run(RotationState("x", 0.0), ("c", "d"), 4.0) == RotationState("c", 4.0, True)


def test_a_compact_promoted_to_primary_gives_way_to_the_candidate_after_it() -> None:
    # a closes: b becomes the primary, so the candidates are c, d
    assert run(RotationState("b", 0.0), ("c", "d"), 4.0) == RotationState("c", 4.0, True)


def test_any_change_of_compact_restarts_the_timer() -> None:
    state = run(RotationState("c", 0.0), ("b", "d"), 7.0)
    assert state.since == 7.0
    assert due(state, ("b", "d"), 7.0, EVERY) == EVERY


def test_one_candidate_never_rotates() -> None:
    state = run(START, ("b",), 0.0)
    assert due(state, ("b",), 0.0, EVERY) is None
    assert run(state, ("b",), 100.0).compact == "b"


def test_no_candidates_means_no_compact() -> None:
    assert run(RotationState("b", 0.0), (), 4.0).compact is None
    assert due(RotationState(None, 0.0), (), 4.0, EVERY) is None


def test_the_next_change_is_always_ahead_right_after_advancing() -> None:
    state = START
    for now in (0.0, 3.0, 10.0, 10.5, 29.99, 30.0, 47.3):
        state = run(state, ("b", "c", "d"), now)
        assert due(state, ("b", "c", "d"), now, EVERY) > 0


def test_advancing_twice_at_the_same_moment_changes_nothing() -> None:
    for state in (START, RotationState("c", 0.0), RotationState("x", 0.0), RotationState("b", 0.0)):
        for now in (0.0, 10.0, 35.0):
            once = run(state, ("b", "c", "d"), now)
            assert run(once, ("b", "c", "d"), now) == once


class Mono:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_a_shared_rotation_shows_the_same_compact_to_every_reader() -> None:
    mono = Mono()
    rotation = CompactRotation(mono, lambda: EVERY)
    seen = []
    for t in (0.0, 5.0, 10.0, 10.0, 20.0):
        mono.t = t
        seen.append(rotation.pick(("b", "c", "d"), ORDER, WALL))
    assert seen == ["b", "b", "c", "c", "d"]
    assert rotation.due(("b", "c", "d"), WALL) == EVERY


def test_the_interval_is_read_each_time_so_a_settings_change_applies() -> None:
    mono, every = Mono(), [10.0]
    rotation = CompactRotation(mono, lambda: every[0])
    rotation.pick(("b", "c"), ORDER, WALL)
    every[0] = 30.0
    mono.t = 10.0
    assert rotation.pick(("b", "c"), ORDER, WALL) == "b"
    assert rotation.due(("b", "c"), WALL) == 20.0


def test_without_a_steady_clock_the_wall_time_drives_it() -> None:
    rotation = CompactRotation(None, lambda: EVERY)
    assert rotation.pick(("b", "c"), ORDER, WALL) == "b"
    assert rotation.pick(("b", "c"), ORDER, WALL.replace(second=10)) == "c"


def test_a_second_candidate_arriving_gets_a_full_interval_before_the_first_rotation() -> None:
    state = run(START, ("b",), 0.0)
    state = run(state, ("b",), 87.0)  # one candidate for a long while
    state = run(state, ("b", "c"), 95.0)
    assert state.compact == "b" and due(state, ("b", "c"), 95.0, EVERY) == EVERY
    assert run(state, ("b", "c"), 104.9).compact == "b" and run(state, ("b", "c"), 105.0).compact == "c"


def test_the_set_shrinking_to_one_and_growing_again_restarts_the_timer() -> None:
    state = run(run(START, ("b", "c"), 0.0), ("b", "c"), 8.0)
    state = run(state, ("b",), 9.0)
    state = run(state, ("b", "d"), 30.0)
    assert state.compact == "b" and due(state, ("b", "d"), 30.0, EVERY) == EVERY


def test_pick_is_atomic_across_threads() -> None:
    import threading

    from tests.fakes import SignallingLock, race

    a_inside, release_a, progress = threading.Event(), threading.Event(), threading.Event()
    times = {"MainThread": 0.0, "A": 5.0, "B": 15.0}

    def monotonic() -> float:
        name = threading.current_thread().name
        if name == "A":
            a_inside.set()
            release_a.wait(5.0)
        return times[name]

    rotation = CompactRotation(monotonic, lambda: EVERY, lock=SignallingLock(progress))
    candidates = ("b", "c")
    rotation.pick(candidates, ORDER, WALL)  # b from 0, rotating
    race(lambda: rotation.pick(candidates, ORDER, WALL), lambda: rotation.pick(candidates, ORDER, WALL),
         a_inside, release_a, progress)
    times["MainThread"] = 15.0
    # B, at 15, moved the compact on to c from 10, so it next rotates at 20. A's stale write would put it back to
    # b from 0, due already.
    assert rotation.due(candidates, WALL) == 5.0
