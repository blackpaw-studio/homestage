"""The header's motion model: a 400 ms ease-out between two header poses, as a pure function of time."""

from __future__ import annotations

from dataclasses import replace

import pytest

from director.card.header.clock import ClockPose, clock_pose, clock_slot, slot_width
from director.card.header.island import Content, Geometry, IslandPose
from director.card.header.motion import (
    DURATION_S, HeaderMotion, MotionTracker, clock_left, ease_out, follow, pose_at, settled,
)
from director.card.header.paint import HeaderPose
from director.card.header.tokens import FRAME, ISLAND_GAP, ISLAND_H, MARGIN

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/New_York")
UTC = timezone.utc
T0 = 100.0
RAIN = Content(prims=(), keyline="#0091ff")
NOTE = Content(prims=(), keyline="#ffb547")


def at(hour: int, minute: int = 14) -> datetime:
    return datetime(2026, 12, 8, hour + 5, minute, tzinfo=UTC)  # New York is UTC-5 in December


def idle(now: datetime) -> HeaderPose:
    return HeaderPose(clock_pose(clock_slot(now, TZ), docked=False))


def island(now: datetime, content: Content = RAIN, key: str | None = "rain") -> HeaderPose:
    slot = clock_slot(now, TZ)
    geo = Geometry(MARGIN + slot.width + ISLAND_GAP)
    return HeaderPose(clock_pose(slot, docked=True), IslandPose(geo, content, key))


def entry(now: datetime = at(9)) -> HeaderMotion:
    return HeaderMotion(idle(now), island(now), T0)


def exit_(now: datetime = at(9)) -> HeaderMotion:
    return HeaderMotion(island(now), idle(now), T0)


def progress(fractions=(0.0, 0.1, 0.25, 0.4, 0.55, 0.7, 0.85, 1.0)):
    return [T0 + f * DURATION_S for f in fractions]


def test_the_easing_starts_fast_and_lands_exactly():
    assert ease_out(0.0) == 0.0 and ease_out(1.0) == 1.0
    steps = [ease_out((i + 1) / 10) - ease_out(i / 10) for i in range(10)]
    assert steps == sorted(steps, reverse=True) and all(s > 0 for s in steps)


def test_it_starts_as_a_circle_as_tall_as_the_island():
    pose = pose_at(entry(), T0)
    assert pose.island is not None
    assert pose.island.geometry.w == pytest.approx(ISLAND_H) and pose.island.geometry.h == ISLAND_H
    assert pose.island.alpha == 0.0


def test_it_ends_as_the_full_island_exactly():
    m = entry()
    assert pose_at(m, T0 + DURATION_S) == m.target
    assert pose_at(m, T0 + 10 * DURATION_S) == m.target
    assert settled(m, T0 + DURATION_S) and not settled(m, T0 + DURATION_S / 2)


def test_the_clock_moves_from_the_centre_to_the_margin_and_the_island_stays_beside_it():
    m = entry(at(10))
    width = slot_width(m.target.clock.text)
    lefts, gaps = [], []
    for t in progress():
        pose = pose_at(m, t)
        lefts.append(clock_left(pose.clock))
        gaps.append(pose.island.geometry.x0 - (lefts[-1] + width))
    assert lefts[0] == pytest.approx(FRAME / 2 - slot_width(m.target.clock.text) / 2, abs=40)  # centred as at rest
    assert lefts[-1] == MARGIN
    assert lefts == sorted(lefts, reverse=True)
    assert gaps == [pytest.approx(ISLAND_GAP)] * len(gaps)  # the island grows out of the clock's side


def test_the_island_grows_monotonically_to_the_right_margin():
    m = entry()
    widths = [pose_at(m, t).island.geometry.w for t in progress()]
    assert widths == sorted(widths) and widths[-1] == pytest.approx(m.target.island.geometry.w)
    assert pose_at(m, T0 + 0.9 * DURATION_S).island.geometry.x1 <= FRAME - MARGIN + 1e-6


def test_the_content_fades_in_over_the_last_60_percent_only():
    m = entry()
    alphas = [pose_at(m, t).island.alpha for t in progress()]
    assert alphas[:4] == [0.0] * 4  # up to 40 % of the time: no content
    assert alphas == sorted(alphas) and alphas[-1] == 1.0 and 0.0 < alphas[5] < 1.0


def test_the_exit_is_the_entry_played_backwards():
    enter, leave = entry(), exit_()
    for f in (0.0, 0.2, 0.5, 0.8, 0.99):  # at 1.0 the exit has no island at all, the entry's first is a circle
        a, b = pose_at(enter, T0 + (1 - f) * DURATION_S), pose_at(leave, T0 + f * DURATION_S)
        ga, gb = a.island.geometry, b.island.geometry
        assert (ga.x0, ga.x1, ga.h) == pytest.approx((gb.x0, gb.x1, gb.h))
        assert a.island.alpha == pytest.approx(b.island.alpha)
        assert clock_left(a.clock) == pytest.approx(clock_left(b.clock))


def test_the_exit_ends_with_no_island_and_the_clock_centred():
    leave = exit_()
    assert pose_at(leave, T0 + DURATION_S) == leave.target and leave.target.island is None


def test_the_rollover_to_10_oclock_animates_the_island_narrower_over_the_same_time():
    start, target = island(at(9, 59)), island(at(10, 0))
    m = HeaderMotion(start, target, T0)
    x0s = [pose_at(m, t).island.geometry.x0 for t in progress()]
    assert x0s[0] == start.island.geometry.x0 and x0s[-1] == target.island.geometry.x0
    assert x0s[-1] > x0s[0] and x0s == sorted(x0s)  # the 10:xx slot is wider, so the island starts later
    assert {pose_at(m, t).island.geometry.x1 for t in progress()} == {FRAME - MARGIN}
    assert all(clock_left(pose_at(m, t).clock) == MARGIN for t in progress())  # the clock stays docked


def test_switching_activities_keeps_the_islands_edges_and_cross_fades_the_content():
    start, target = island(at(9), RAIN, "rain"), island(at(9), NOTE, "garage")
    m = HeaderMotion(start, target, T0)
    for t in progress():
        pose = pose_at(m, t)
        assert pose.island.geometry == target.island.geometry
        below = sum(layer.alpha for layer in pose.island.below)
        assert below + pose.island.alpha == pytest.approx(1.0)  # one island's worth of ink throughout
    first, last = pose_at(m, T0), pose_at(m, T0 + DURATION_S)
    assert first.island.alpha == 0.0 and first.island.below[0].content is RAIN
    assert last.island == target.island


def test_a_new_target_mid_flight_starts_from_where_it_is():
    m = entry()
    now = T0 + 0.1
    here = pose_at(m, now)
    back = follow(m, idle(at(9)), now)
    assert pose_at(back, now) == here  # no jump at the retarget
    assert back.t0 == now and not back.from_rest
    ends = [pose_at(back, now + f * DURATION_S) for f in (0.5, 1.0)]
    assert ends[-1] == back.target and clock_left(ends[0].clock) < clock_left(ends[1].clock)  # on its way back to the centre


def test_a_retarget_mid_entry_to_no_island_fades_the_content_out_over_the_first_60_percent():
    m = HeaderMotion(idle(at(9)), island(at(9)), T0)
    now = T0 + 0.3 * DURATION_S
    back = follow(m, idle(at(9)), now)
    start_alpha = pose_at(back, now).island.alpha
    alphas = [pose_at(back, now + f * DURATION_S).island.alpha for f in (0.0, 0.3, 0.6, 0.9)]
    assert alphas[0] == start_alpha and alphas == sorted(alphas, reverse=True) and alphas[2] == 0.0


class TestTracker:
    def test_the_first_target_is_shown_as_it_is(self):
        tracker = MotionTracker()
        assert tracker.pose(island(at(9)), T0) == island(at(9)) and not tracker.animating(T0)

    def test_a_new_island_animates_and_then_settles(self):
        tracker = MotionTracker()
        tracker.pose(idle(at(9)), T0)
        first = tracker.pose(island(at(9)), T0 + 1)
        assert first.island.alpha == 0.0 and tracker.animating(T0 + 1)
        assert tracker.animating(T0 + 1 + DURATION_S / 2)
        assert tracker.animating(T0 + 1 + DURATION_S)  # until the rest pose has been painted, whatever the clock says
        assert tracker.pose(island(at(9)), T0 + 1 + DURATION_S) == island(at(9))
        assert not tracker.animating(T0 + 1 + DURATION_S)

    def test_a_clock_tick_alone_is_no_motion(self):
        tracker = MotionTracker()
        tracker.pose(idle(at(9, 14)), T0)
        assert tracker.pose(idle(at(9, 15)), T0 + 60) == idle(at(9, 15)) and not tracker.animating(T0 + 60)

    def test_new_content_in_the_same_activity_and_place_replaces_it_without_motion(self):
        tracker = MotionTracker()
        tracker.pose(island(at(9), RAIN), T0)
        tracker.pose(island(at(9), replace(RAIN, keyline="#ffffff")), T0 + 1)
        assert not tracker.animating(T0 + 1)

    def test_the_clock_text_follows_the_newest_target_during_a_motion(self):
        tracker = MotionTracker()
        tracker.pose(idle(at(9, 14)), T0)
        tracker.pose(island(at(9, 14)), T0 + 1)
        later = tracker.pose(island(at(9, 15)), T0 + 1.1)
        assert later.clock.text.endswith("15")
        assert tracker.animating(T0 + 1.1)


def test_a_moving_island_paints_no_content_before_the_fade_and_none_outside_its_capsule():
    from director.card.header.island import island_layer
    from director.card.header.shapes import T

    word = Content(prims=(T(FRAME - MARGIN - 100, 110, 52, 600, "#f3f3f3", "Rain in 12 min", anchor="rs"),),
                   keyline="#0091ff")
    m = HeaderMotion(idle(at(9)), island(at(9), word), T0)

    def bright(t: float):
        pose = pose_at(m, t).island
        layer = island_layer(pose, (FRAME, 190))
        light = layer.convert("L").point(lambda v: 255 if v > 150 else 0)
        return pose.geometry, light.getbbox()

    _, early = bright(T0 + 0.1 * DURATION_S)
    assert early is None  # the capsule is black: nothing is drawn in it until the content fades in
    geo, mid = bright(T0 + 0.8 * DURATION_S)
    assert mid is not None and mid[0] >= geo.x0 and mid[2] <= geo.x1


async def test_a_transition_is_timed_by_the_injected_monotonic_clock_not_by_wall_time():
    """An NTP step (the `now` a frame is drawn for jumping back an hour) must neither freeze nor skip a motion."""
    from datetime import timedelta

    from PIL import Image

    from director.card.header.renderer import HeaderedRenderer
    from director.card.render import RenderResult
    from tests.fakes import FakeClock

    class Inner:
        def render(self, *args, **kwargs):
            return RenderResult(Image.new("RGB", (272, 272)), None, ())

    class Source:
        target = idle(at(9))

        def pose(self, now, content):
            return self.target

        def key(self, now):
            return None

        def shown(self, key):
            return None

        def add_listener(self, listener):
            return lambda: None

        def with_clock(self, on):
            return self

    clock, source = FakeClock(at(9)), Source()
    renderer = HeaderedRenderer(Inner(), source, clock)
    renderer.render(clock.now())
    source.target = island(at(9))
    renderer.repaint(clock.now())  # the motion starts here
    await clock.advance(0.2)
    stepped = clock.now() - timedelta(hours=1)  # the wall clock jumps back
    renderer.repaint(stepped)
    assert renderer.header_animating(stepped)
    await clock.advance(0.3)  # 0.5 s of monotonic time in all
    assert renderer.header_animating(clock.now() - timedelta(hours=1))  # the rest pose is still owed
    renderer.repaint(clock.now() - timedelta(hours=1))
    assert not renderer.header_animating(clock.now() - timedelta(hours=1))


# ---- two at once ------------------------------------------------------------------------------------------------

from director.card.header.tokens import PAIR_GAP  # noqa: E402

X1 = FRAME - MARGIN
OPEN = Content(prims=(), keyline="#ffd60a")
WIND = Content(prims=(), keyline="#ff8a1f")


def pair(now: datetime, cw: float = 250.0, primary=(RAIN, "rain"), compact=(OPEN, "door")) -> HeaderPose:
    slot = clock_slot(now, TZ)
    cgeo = Geometry(X1 - cw, X1)
    pgeo = Geometry(MARGIN + slot.width + ISLAND_GAP, cgeo.x0 - PAIR_GAP)
    return HeaderPose(clock_pose(slot, docked=True), IslandPose(pgeo, replace(primary[0], keyline="#000001"), primary[1]),
                      IslandPose(cgeo, compact[0], compact[1]))


def seen(slot: IslandPose | None):
    """What a slot shows: where it is and the layers that are visible in it."""
    if slot is None:
        return None
    return slot.geometry, tuple((lay.content, lay.alpha, lay.dx) for lay in slot.layers if lay.alpha > 0)


def one_to_two() -> HeaderMotion:
    return HeaderMotion(island(at(9)), pair(at(9)), T0)


def two_to_one() -> HeaderMotion:
    return HeaderMotion(pair(at(9)), island(at(9)), T0)


def test_the_compact_starts_as_a_circle_hidden_under_the_primarys_right_end() -> None:
    pose = pose_at(one_to_two(), T0)
    assert pose.compact.geometry == Geometry(X1 - ISLAND_H, X1) and pose.compact.alpha == 0.0
    assert seen(pose.compact)[1] == ()
    assert seen(pose.island) == seen(island(at(9)).island)  # the primary is still the lone island


def test_one_to_two_ends_exactly_on_the_pair_and_grows_the_compact_leftwards() -> None:
    m = one_to_two()
    assert pose_at(m, T0 + DURATION_S) == m.target
    x0s = [pose_at(m, t).compact.geometry.x0 for t in progress()[:-1]]
    assert x0s == sorted(x0s, reverse=True) and {pose_at(m, t).compact.geometry.x1 for t in progress()} == {X1}


def test_the_primary_narrows_as_the_compact_grows() -> None:
    m = one_to_two()
    x1s = [pose_at(m, t).island.geometry.x1 for t in progress()]
    assert x1s[0] == X1 and x1s[-1] == m.target.island.geometry.x1 and x1s == sorted(x1s, reverse=True)


def numbers(pose: HeaderPose) -> list:
    """Every slot's geometry, layer alphas and shifts, and the clock's x: what a frame is drawn from."""
    out = [clock_left(pose.clock)]
    for slot in (pose.island, pose.compact):
        g = slot.geometry
        out += [g.x0, g.x1, g.top, g.h, *(v for lay in slot.layers for v in (lay.alpha, lay.dx))]
    return out


def test_two_to_one_is_one_to_two_played_backwards() -> None:
    for f in (0.0, 0.1, 0.3, 0.5, 0.75, 0.99):
        back, ahead = pose_at(two_to_one(), T0 + f * DURATION_S), pose_at(one_to_two(), T0 + (1 - f) * DURATION_S)
        assert numbers(back) == pytest.approx(numbers(ahead), abs=1e-9)
        assert [lay.content for lay in back.island.layers] == [lay.content for lay in ahead.island.layers]
    assert pose_at(two_to_one(), T0 + DURATION_S) == island(at(9))


def test_a_rotation_keeps_the_compacts_right_end_and_the_gap_on_every_frame() -> None:
    start, target = pair(at(9), 250.0), pair(at(9), 310.0, compact=(WIND, "alert"))
    m = HeaderMotion(start, target, T0)
    assert seen(pose_at(m, T0).compact) == seen(start.compact) and seen(pose_at(m, T0).island) == seen(start.island)
    for t in progress():
        pose = pose_at(m, t)
        assert pose.compact.geometry.x1 == X1
        assert pose.compact.geometry.x0 - pose.island.geometry.x1 == pytest.approx(PAIR_GAP, abs=1e-9)
    assert pose_at(m, T0 + DURATION_S) == target


def test_a_rotation_cross_fades_the_compact_with_its_old_content_following_the_left_edge() -> None:
    start, target = pair(at(9), 250.0), pair(at(9), 310.0, compact=(WIND, "alert"))
    pose = pose_at(HeaderMotion(start, target, T0), T0 + DURATION_S / 2)
    (old,) = pose.compact.below
    assert old.content == OPEN and 0 < old.alpha < 1 and pose.compact.alpha == pytest.approx(0.5)
    assert old.dx == pytest.approx(pose.compact.geometry.x0 - start.compact.geometry.x0)


def test_a_primary_change_with_three_active_never_empties_a_slot() -> None:
    start = pair(at(9), 250.0, primary=(RAIN, "rain"), compact=(OPEN, "door"))
    target = pair(at(9), 310.0, primary=(OPEN, "door"), compact=(WIND, "alert"))
    m = HeaderMotion(start, target, T0)
    for t in progress():
        pose = pose_at(m, t)
        for slot in (pose.island, pose.compact):
            assert sum(lay.alpha for lay in slot.layers) == pytest.approx(1.0)


def test_a_retarget_mid_flight_starts_both_islands_from_where_they_are() -> None:
    tracker = MotionTracker()
    tracker.pose(island(at(9)), T0)
    tracker.pose(pair(at(9)), T0 + 1)
    here = pose_at(HeaderMotion(island(at(9)), pair(at(9)), T0 + 1), T0 + 1.15)
    rotated = pair(at(9), 310.0, compact=(WIND, "alert"))
    now = tracker.pose(rotated, T0 + 1.15)
    assert (seen(now.island), seen(now.compact)) == (seen(here.island), seen(here.compact))
    assert tracker.pose(rotated, T0 + 1.15 + DURATION_S) == rotated


def test_a_rotation_is_a_motion_and_a_new_look_of_the_same_pair_is_not() -> None:
    tracker = MotionTracker()
    tracker.pose(pair(at(9)), T0)
    tracker.pose(pair(at(9), compact=(replace(OPEN, keyline="#ffffff"), "door")), T0 + 1)
    assert not tracker.animating(T0 + 1)
    tracker.pose(pair(at(9), compact=(WIND, "alert")), T0 + 2)
    assert tracker.animating(T0 + 2)
