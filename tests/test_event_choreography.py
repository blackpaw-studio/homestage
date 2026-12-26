"""Where every lantern is: motion is continuous, and nothing pops in, out or across a wrap."""

from __future__ import annotations

import pytest

from director.card.event.choreography import (
    GATHER_EVERY_S,
    GATHER_FIRST_S,
    MAX_STEP_PX,
    MESSAGE_S,
    MESSAGES_FROM_S,
    READABLE_S,
    SONG_FADE_S,
    TICK_S,
    LanternPose,
    gather_at,
    messages_at,
    next_t,
    poses,
    song_alphas,
)
from director.card.event.digits import digit_slots
from director.card.event.still import STILL_S

FAINT = 0.03  # too dim to see: a lantern may come, go or wrap only at or below this
MAX_FADE = 0.15  # the most a lantern may brighten or dim in one frame: a fade of about a second at its steepest
AT_SLOT_PX = 6.0  # a gathered lantern bobs about its slot by less than this
LATER_S = 6 * 3600.0


def seen(p: LanternPose | None) -> float:
    return 0.0 if p is None else max(p.on, p.glow)


def by_key(t: float, age: int | None) -> dict[str, LanternPose]:
    found = poses(t, () if age is None else digit_slots(age))
    assert len({p.key for p in found}) == len(found)
    return {p.key: p for p in found}


@pytest.mark.parametrize(("start", "age"), [(0.0, None), (0.0, 2), (0.0, 108), (LATER_S, 2)])
def test_no_lantern_jumps_or_pops(start: float, age: int | None) -> None:
    before = by_key(start, age)
    for i in range(1, round(120 / TICK_S)):
        after = by_key(start + i * TICK_S, age)
        for key in before.keys() | after.keys():
            a, b = before.get(key), after.get(key)
            assert abs(seen(a) - seen(b)) <= MAX_FADE, (key, i)
            if max(seen(a), seen(b)) > FAINT:
                assert a is not None and b is not None, (key, i)
                assert max(abs(a.x - b.x), abs(a.y - b.y)) <= MAX_STEP_PX, (key, i)
        before = after


def test_poses_depend_on_time_alone() -> None:
    slots = digit_slots(47)
    first = poses(1234.5, slots)
    poses(9.0, slots)
    assert poses(1234.5, slots) == first


@pytest.mark.parametrize("age", [1, 2, 47, 108])
def test_the_number_is_readable_long_enough_and_every_time(age: int) -> None:
    slots = digit_slots(age)

    def formed(t: float) -> bool:
        there = [p for p in poses(t, slots) if p.layer == "digit"]
        return len(there) == len(slots) and all(
            p.on > .8 and abs(p.x - s.x) < AT_SLOT_PX and abs(p.y - s.y) < AT_SLOT_PX for p, s in zip(there, slots))

    for moment in (0, 1, 7):
        start = GATHER_FIRST_S + moment * GATHER_EVERY_S
        held = sum(formed(start + i * TICK_S) for i in range(round(GATHER_EVERY_S / TICK_S))) * TICK_S
        assert held >= READABLE_S - 1.0  # it already reads a little before the last lantern settles


def test_without_an_age_only_the_ambient_motion_is_left() -> None:
    t = GATHER_FIRST_S + 8
    assert not [p for p in poses(t, ()) if p.layer == "digit"]
    dimmed = {p.key: p.on for p in poses(t, digit_slots(2))}
    assert any(p.on > dimmed[p.key] for p in poses(t, ()) if p.key in dimmed)  # the sky never dims for a number


@pytest.mark.parametrize("age", [2, 88, 120])
def test_no_ambient_lantern_shines_inside_the_number(age: int) -> None:
    slots = digit_slots(age)
    x0, x1 = min(s.x for s in slots), max(s.x for s in slots)
    for moment in range(12):
        for p in poses(GATHER_FIRST_S + 9 + moment * GATHER_EVERY_S, slots):
            if p.layer == "sky" and x0 <= p.x <= x1 and 180 < p.y < 420:
                assert seen(p) <= FAINT


def test_gatherings_repeat_and_the_sky_clears_between_them() -> None:
    assert gather_at(GATHER_FIRST_S - .1) == (None, 0.0)
    age, focus = gather_at(GATHER_FIRST_S + 9)
    assert age == pytest.approx(9) and focus == 1
    assert gather_at(GATHER_FIRST_S + 9 + 100 * GATHER_EVERY_S)[0] == pytest.approx(9)
    assert gather_at(GATHER_FIRST_S + GATHER_EVERY_S - 1) == (None, 0.0)


def test_time_steps_evenly_through_jitter() -> None:
    t = 10.0
    for i, jitter in enumerate((.01, -.02, .025, 0.0), start=1):
        t = next_t(t, 10.0 + i * TICK_S + jitter)
        assert t == pytest.approx(10.0 + i * TICK_S)


def test_time_catches_up_after_a_stall_and_never_goes_back() -> None:
    assert next_t(10.0, 13.0) == 13.0
    wall, t = 13.0, 13.0
    for step in (.5, .001, .001, .001, -1.0, .2, TICK_S, TICK_S):
        wall += step
        after = next_t(t, wall)
        assert after >= t
        t = after
    assert next_t(20.0, 5.0) == 20.0  # far ahead of the wall: wait for it


def test_a_song_change_never_shows_both_at_full_strength() -> None:
    assert song_alphas(0.0) == (1.0, 0.0)
    assert song_alphas(SONG_FADE_S) == (0.0, 1.0)
    steps = [song_alphas(i * SONG_FADE_S / 40) for i in range(41)]
    assert all(old + new <= 1.0 for old, new in steps)
    assert all(a[0] >= b[0] and a[1] <= b[1] for a, b in zip(steps, steps[1:]))


# ---- the fine print ------------------------------------------------------------------------------

HOURS = 5 * 3600.0


def strengths(t: float, count: int) -> dict[int, float]:
    """How solid each message is at `t`."""
    return {i: sum(alpha for at, alpha in messages_at(t, count) if at == i) for i in range(count)}


@pytest.mark.parametrize("count", [1, 2, 3, 40])
@pytest.mark.parametrize("start", [0.0, HOURS])
def test_messages_never_jump_from_one_frame_to_the_next(count: int, start: float) -> None:
    moments = [start + i * TICK_S for i in range(round((count + 1) * MESSAGE_S / TICK_S))]
    seen = [strengths(t, count) for t in moments]
    assert max(abs(b[i] - a[i]) for a, b in zip(seen, seen[1:]) for i in range(count)) < .2


def test_messages_take_turns_in_order_and_start_over() -> None:
    shown = [max(now, key=now.get) for now in (strengths(MESSAGES_FROM_S + (k + .5) * MESSAGE_S, 3) for k in range(7))]
    assert shown == [0, 1, 2, 0, 1, 2, 0]


def test_two_messages_are_never_readable_at_once() -> None:
    for i in range(round(3 * MESSAGE_S / TICK_S)):
        assert sum(alpha > 0 for alpha in strengths(i * TICK_S, 3).values()) <= 1


def test_a_lone_message_never_fades_once_it_is_here() -> None:
    assert all(strengths(MESSAGES_FROM_S + 2 + i * TICK_S, 1) == {0: 1.0} for i in range(round(3 * MESSAGE_S / TICK_S)))


def test_the_first_message_waits_for_the_entrance() -> None:
    assert not any(strengths(MESSAGES_FROM_S, 3).values())
    assert strengths(STILL_S, 3) == {0: 1.0, 1: 0.0, 2: 0.0}


def test_no_messages_show_nothing() -> None:
    assert messages_at(HOURS, 0) == ()
