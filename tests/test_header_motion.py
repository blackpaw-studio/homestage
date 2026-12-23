"""The header's motion model: a damped spring between two header poses, as a pure function of time."""

from __future__ import annotations

from dataclasses import replace

import pytest
from PIL import ImageChops

from director.card.header.clock import ClockPose, clock_pose, clock_slot, slot_width
from director.card.header.island import Content, Geometry, IslandPose, island_layer
from director.card.header.motion import (
    CROSS_S, FADE_S, OVERSHOOT, SETTLE_PX, SETTLE_S, SETTLE_TRAVEL, HeaderMotion, MotionTracker, clock_left,
    fade_progress, follow, pose_at, settled, spring_g, spring_s, velocity_at,
)
from director.card.header.paint import HeaderPose
from director.card.header.shapes import T
from director.card.header.tokens import FRAME, ISLAND_GAP, ISLAND_H, MARGIN, RESERVE

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/New_York")
UTC = timezone.utc
T0 = 100.0
EPS = 1e-6  # T0 + SETTLE_S - T0 is a hair under SETTLE_S in floating point: "at rest" means a hair past it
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
    return [T0 + f * SETTLE_S + (EPS if f >= 1.0 else 0.0) for f in fractions]


def every_ms(until: float = SETTLE_S):
    """T0 and every millisecond after it, until `until` seconds in."""
    return [T0 + i / 1000 for i in range(int(until * 1000) + 1)]


def speeds(v) -> list[float]:
    """Every channel of a HeaderVelocity, flat."""
    return [v.clock_x, *(c for g in (v.island, v.compact) if g is not None for c in (g.x0, g.x1, g.top, g.h))]


# ---- the spring --------------------------------------------------------------------------------------------------


def test_the_spring_starts_from_rest_and_ends_at_the_target():
    assert spring_s(0.0) == 0.0 and spring_g(0.0) == 0.0  # no step, and no speed (s' is proportional to g)
    assert spring_s(2.0) == pytest.approx(1.0, abs=1e-9)
    assert spring_s(1e-3) < 1e-3  # it eases in


def test_the_spring_overshoots_by_about_six_percent_and_never_more_than_ten():
    peak = max(spring_s(i / 1000) for i in range(1000))
    assert peak - 1 == pytest.approx(OVERSHOOT, abs=0.01) and peak - 1 <= 0.10


def test_the_spring_is_within_half_a_pixel_of_the_target_after_about_550_ms_for_the_longest_move():
    last_off = max(i / 1000 for i in range(2000) if abs(1 - spring_s(i / 1000)) * SETTLE_TRAVEL > SETTLE_PX)
    assert 0.45 <= last_off <= 0.60


def test_the_spring_reaches_its_target_first_at_the_crossing_time_and_no_frame_covers_a_third_of_the_travel_more():
    assert spring_s(CROSS_S) == pytest.approx(1.0, abs=1e-9) and spring_s(CROSS_S - 1e-3) < 1.0
    assert max(spring_s(t / 1000 + 1 / 30) - spring_s(t / 1000) for t in range(550)) < 0.40  # 15 fps ease: 31 %


def test_it_starts_as_a_circle_as_tall_as_the_island():
    pose = pose_at(entry(), T0)
    assert pose.island is not None
    assert pose.island.geometry.w == pytest.approx(ISLAND_H) and pose.island.geometry.h == ISLAND_H
    assert pose.island.alpha == 0.0


def test_it_ends_as_the_full_island_exactly():
    m = entry()
    assert pose_at(m, T0 + SETTLE_S + EPS) == m.target
    assert pose_at(m, T0 + 10 * SETTLE_S) == m.target
    assert settled(m, T0 + SETTLE_S + EPS) and not settled(m, T0 + SETTLE_S / 2)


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
    assert lefts[:4] == sorted(lefts[:4], reverse=True)  # heading for the margin (then it rings a little)
    assert gaps == [pytest.approx(ISLAND_GAP)] * len(gaps)  # the island grows out of the clock's side


def test_the_island_overshoots_its_right_margin_a_little_and_stays_in_the_frame():
    m = entry()
    x1s = [pose_at(m, t).island.geometry.x1 for t in every_ms()]
    target = m.target.island.geometry.x1
    assert max(x1s) > target + 1  # the overshoot is shown, not clamped to the target
    assert max(x1s) - target <= 0.10 * (target - ISLAND_H)  # at most a tenth of the travel
    assert max(x1s) <= FRAME and min(x1s) >= ISLAND_H


def test_the_island_never_leaves_the_frame_or_the_band_or_gets_thinner_than_its_circle_while_it_moves():
    for m in (entry(), exit_(), one_to_two(), two_to_one(), HeaderMotion(island(at(9, 59)), island(at(10, 0)), T0)):
        for t in every_ms():
            for slot in (pose_at(m, t).island, pose_at(m, t).compact):
                if slot is None:
                    continue
                g = slot.geometry
                assert g.x0 >= 0 and g.x1 <= FRAME and g.w >= g.h - 1e-9
                assert g.top >= 0 and g.top + g.h <= RESERVE


def test_the_content_fades_in_on_a_springs_progress_after_the_shape_and_stays_between_nothing_and_everything():
    m = entry()
    alphas = [pose_at(m, t).island.alpha for t in every_ms()]
    assert all(0.0 <= a <= 1.0 for a in alphas)
    quiet = [a for t, a in zip(every_ms(), alphas) if fade_progress(t - T0) <= 0.4]
    assert quiet and quiet == [0.0] * len(quiet)  # no content until the fade is 40 % of the way
    assert alphas == sorted(alphas) and alphas[-1] == 1.0  # and it does not flicker as the spring rings


def test_the_exit_is_a_forward_spring_that_drops_the_island_at_its_circle_and_never_thins_it_past_that():
    leave = exit_()
    before = pose_at(leave, T0 + CROSS_S - 1e-3)
    assert before.island is not None and before.island.geometry.w == pytest.approx(ISLAND_H, abs=5)
    for t in every_ms():
        pose = pose_at(leave, t)
        if t - T0 >= CROSS_S:
            assert pose.island is None  # no empty black circle waits for the clock to finish
        else:
            assert pose.island.geometry.w >= ISLAND_H - 1e-9
    alphas = [pose_at(leave, t).island.alpha for t in every_ms(CROSS_S - 1e-3)]
    assert alphas == sorted(alphas, reverse=True) and alphas[0] == 1.0  # the content goes first


def present_ms(m: HeaderMotion, slot: str, start: float = T0):
    """(t, pose of `slot`) for every millisecond of the move that the slot is there, and the first one it is not."""
    out = []
    for t in every_ms(SETTLE_S + 0.01):
        if t < start:
            continue
        pose = getattr(pose_at(m, t), slot)
        out.append((t, pose))
        if pose is None:
            break
    return out


def test_an_exiting_island_fades_whole_to_nothing_before_it_is_dropped_and_is_dropped_at_the_first_crossing():
    seen = present_ms(exit_(), "island")
    *shown, (dropped_at, none) = seen
    assert none is None and dropped_at - T0 == pytest.approx(CROSS_S, abs=2e-3)
    capsules = [pose.capsule for _, pose in shown]
    assert capsules[0] == 1.0 and capsules == sorted(capsules, reverse=True)  # the fill, key line and content together
    assert capsules[-1] == 0.0  # nothing that can be seen is removed


def test_a_part_grown_island_closed_in_a_hurry_is_just_as_gone_when_it_is_dropped_however_wide_it_was():
    m = follow(entry(), idle(at(9)), T0 + 0.05)  # opened 50 ms ago: wide, and still moving
    assert pose_at(m, m.t0).island.geometry.w > ISLAND_H + 20
    *shown, (_, none) = present_ms(m, "island", m.t0)
    assert none is None and shown[-1][1].capsule == 0.0


def test_a_compact_that_goes_under_a_staying_primary_fades_whole_before_the_move_ends():
    *shown, (_, none) = present_ms(two_to_one(), "compact")
    assert none is None and shown[-1][1].capsule == 0.0
    assert [pose.capsule for _, pose in shown] == sorted((pose.capsule for _, pose in shown), reverse=True)


@pytest.mark.parametrize("closed_for", (0.05, 0.2, 0.5))
def test_a_reopen_after_a_close_is_a_fresh_appear_from_a_faded_circle_or_a_return_of_the_fading_island(closed_for):
    closing = follow(entry(), idle(at(9)), T0 + 0.3)
    now = closing.t0 + closed_for
    here = pose_at(closing, now).island
    reopened = follow(closing, island(at(9)), now)
    first = pose_at(reopened, now).island
    assert first is not None
    if here is None:  # it had already been dropped: it comes back as the appear does
        assert first.geometry.w == pytest.approx(ISLAND_H) and first.alpha == 0.0 and first.capsule == 1.0
    else:  # still on its way out: it turns round from where it is, and its capsule comes back
        assert (first.geometry, first.capsule) == (here.geometry, here.capsule)
        capsules = [pose_at(reopened, now + i / 1000).island.capsule for i in range(0, 480, 10)]
        assert capsules == sorted(capsules) and capsules[-1] == 1.0


def test_the_exit_ends_with_no_island_and_the_clock_centred():
    leave = exit_()
    assert pose_at(leave, T0 + SETTLE_S + EPS) == leave.target and leave.target.island is None
    mid = pose_at(leave, T0 + CROSS_S + 0.05)
    assert mid.island is None and mid.clock is not None  # the clock is still settling


def test_the_rollover_to_10_oclock_springs_the_island_narrower_over_the_same_time():
    start, target = island(at(9, 59)), island(at(10, 0))
    m = HeaderMotion(start, target, T0)
    x0s = [pose_at(m, t).island.geometry.x0 for t in progress()]
    assert x0s[0] == start.island.geometry.x0 and x0s[-1] == target.island.geometry.x0
    assert x0s[1] > x0s[0] and x0s[-1] > x0s[0]  # the 10:xx slot is wider, so the island starts later
    assert {pose_at(m, t).island.geometry.x1 for t in progress()} == {FRAME - MARGIN}
    assert all(clock_left(pose_at(m, t).clock) == MARGIN for t in progress())  # the clock stays docked


def test_switching_activities_keeps_the_islands_edges_and_cross_fades_the_content():
    start, target = island(at(9), RAIN, "rain"), island(at(9), NOTE, "garage")
    m = HeaderMotion(start, target, T0)
    for t in every_ms():
        pose = pose_at(m, t)
        assert pose.island.geometry == target.island.geometry
        below = sum(layer.alpha for layer in pose.island.below)
        assert below + pose.island.alpha == pytest.approx(1.0)  # one island's worth of ink throughout
    first, last = pose_at(m, T0), pose_at(m, T0 + SETTLE_S + EPS)
    assert first.island.alpha == 0.0 and first.island.below[0].content is RAIN
    assert last.island == target.island


def test_a_new_target_mid_flight_starts_from_where_it_is():
    m = entry()
    now = T0 + 0.1
    here = pose_at(m, now)
    back = follow(m, idle(at(9)), now)
    assert pose_at(back, now) == here  # no jump at the retarget
    assert back.t0 == now
    assert pose_at(back, now + SETTLE_S + EPS) == back.target
    lefts = [clock_left(pose_at(back, now + dt).clock) for dt in (0.0, 0.03, 0.06, 0.09)]
    assert lefts[-1] > lefts[-2] > min(lefts)  # it carries on a moment (momentum), then heads back to the centre


def test_a_retarget_mid_entry_to_no_island_fades_the_content_out_on_the_springs_first_stretch():
    m = HeaderMotion(idle(at(9)), island(at(9)), T0)
    now = T0 + 0.03
    back = follow(m, idle(at(9)), now)
    start_alpha = pose_at(back, now).island.alpha
    alphas = [pose_at(back, now + dt).island.alpha for dt in (0.0, 0.02, 0.04, 0.06, 0.08)]
    assert alphas[0] == start_alpha and alphas == sorted(alphas, reverse=True) and alphas[-1] == 0.0


def edge_steps(m: HeaderMotion, now: float, after: HeaderMotion) -> tuple[float, float]:
    """The island's right edge's movement over the frame before `now` (under `m`) and the frame after (under `after`)."""
    x1 = lambda motion, t: pose_at(motion, t).island.geometry.x1
    frame = 1 / 30
    return x1(m, now) - x1(m, now - frame), x1(after, now + frame) - x1(after, now)


@pytest.mark.parametrize("elapsed", (0.03, 0.08, 0.15, 0.30))
def test_a_retarget_the_same_way_keeps_the_edges_direction_and_does_not_pause_them(elapsed):
    m = entry()
    now = T0 + elapsed
    before, after = edge_steps(m, now, follow(m, m.target, now))
    assert before * after > 0  # no sign flip in the frame after the retarget
    assert abs(after) > 0.2 * abs(before)  # and no pause


def test_a_retarget_the_other_way_may_turn_the_edge_round():
    m = entry()
    now = T0 + 0.08
    back = follow(m, idle(at(9)), now)
    _, after = edge_steps(m, now, back)
    assert after > 0  # the island was growing fast: it does not stop dead ...
    x1s = [pose_at(back, now + i / 1000).island.geometry.x1 for i in range(int(CROSS_S * 1000) - 1)]
    assert x1s[-1] < max(x1s)  # ... but it turns round, and heads for its circle


STEP_S = 1e-4  # the finite difference's step: 0.1 ms
CONTINUITY_PX_S = 50.0  # A retarget changes the spring's pull, so the speed either side of it differs by the pull
#                         (up to ~2e5 px/s² on the longest move) times that step: about 20 px/s. A header that forgot
#                         its momentum would differ by the speed itself, thousands.


def edge_speeds(m: HeaderMotion, now: float, after: HeaderMotion) -> tuple[list[float], list[float]]:
    """The clock's, the island's left and its right edge's speed (px/s) just before `now` under `m` and just after it
    under `after`, by finite differences of `pose_at`."""
    channels = (lambda p: clock_left(p.clock), lambda p: p.island.geometry.x0, lambda p: p.island.geometry.x1)
    speed = lambda motion, t0, t1, of: (of(pose_at(motion, t1)) - of(pose_at(motion, t0))) / (t1 - t0)
    return ([speed(m, now - STEP_S, now, of) for of in channels], [speed(after, now, now + STEP_S, of) for of in channels])


def test_the_speed_is_zero_from_rest():
    m = entry()
    assert all(v == pytest.approx(0.0, abs=1e-6) for v in speeds(velocity_at(m, T0)))
    assert all(v == pytest.approx(0.0, abs=1e-6) for v in speeds(follow(m, idle(at(9)), T0).velocity))


@pytest.mark.parametrize("elapsed", (0.03, 0.08, 0.15, 0.30))
@pytest.mark.parametrize("target", (lambda: entry().target, lambda: idle(at(9)), lambda: island(at(10))),
                         ids=("same", "exit", "wider"))
def test_the_edges_keep_their_speed_across_a_retarget_measured_on_the_poses(elapsed, target):
    m = entry()
    now = T0 + elapsed
    before, after = edge_speeds(m, now, follow(m, target(), now))
    assert before == pytest.approx(after, abs=CONTINUITY_PX_S)
    if max(abs(v) for v in before) > 1000:  # moving fast: a retarget that forgot the speed is plain to see
        _, forgot = edge_speeds(m, now, HeaderMotion(pose_at(m, now), target(), now))
        assert max(abs(b - f) for b, f in zip(before, forgot)) > 10 * CONTINUITY_PX_S  # so this test can tell


def test_pose_at_is_a_pure_function_of_the_motion_and_the_time():
    m = follow(entry(), idle(at(9)), T0 + 0.08)
    assert [pose_at(m, T0 + 0.1 + i / 100) for i in range(5)] == [pose_at(m, T0 + 0.1 + i / 100) for i in range(5)]
    assert pose_at(m, T0 + 0.15) == pose_at(m, T0 + 0.15)


class TestTracker:
    def test_the_first_target_is_shown_as_it_is(self):
        tracker = MotionTracker()
        assert tracker.pose(island(at(9)), T0) == island(at(9)) and not tracker.animating(T0)

    def test_a_new_island_animates_and_then_settles(self):
        tracker = MotionTracker()
        tracker.pose(idle(at(9)), T0)
        first = tracker.pose(island(at(9)), T0 + 1)
        assert first.island.alpha == 0.0 and tracker.animating(T0 + 1)
        assert tracker.animating(T0 + 1 + SETTLE_S / 2)
        assert tracker.animating(T0 + 1 + SETTLE_S + EPS)  # until the rest pose has been painted, whatever the clock says
        assert tracker.pose(island(at(9)), T0 + 1 + SETTLE_S + EPS) == island(at(9))
        assert not tracker.animating(T0 + 1 + SETTLE_S + EPS)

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

    _, early = bright(T0 + 0.04)
    assert early is None  # the capsule is black: nothing is drawn in it until the content fades in
    geo, mid = bright(T0 + 0.40)
    assert mid is not None and mid[0] >= geo.x0 and mid[2] <= geo.x1


def test_a_faded_capsule_is_painted_whole_at_that_alpha_and_not_at_all_at_zero():
    from director.card.header.island import island_layer
    from director.card.header.shapes import T

    word = Content(prims=(T(600, 110, 52, 600, "#f3f3f3", "Rain in 12 min", anchor="ls"),), keyline="#0091ff")
    base = island(at(9), word).island

    def alpha_peak(capsule: float) -> tuple[int, tuple | None]:
        layer = island_layer(replace(base, capsule=capsule), (FRAME, RESERVE))
        alpha = layer.getchannel("A")
        return alpha.getextrema()[1], alpha.getbbox()

    full, half, gone = alpha_peak(1.0), alpha_peak(0.5), alpha_peak(0.0)
    assert full[0] == 255 and half[0] == pytest.approx(128, abs=1) and gone == (0, None)  # fill, keyline and ink alike
    assert half[1] == pytest.approx(full[1], abs=1)  # the same shape (its faintest edge pixels round away), fainter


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
    await clock.advance(0.4)  # 0.6 s of monotonic time in all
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
    assert pose_at(m, T0 + SETTLE_S + EPS) == m.target
    x0s = [pose_at(m, T0 + i / 1000).compact.geometry.x0 for i in range(int(CROSS_S * 1000))]
    assert x0s == sorted(x0s, reverse=True)  # leftwards until it first reaches its place (then it rings)
    assert {pose_at(m, t).compact.geometry.x1 for t in progress()} == {X1}


def test_the_primary_narrows_as_the_compact_grows() -> None:
    m = one_to_two()
    x1s = [pose_at(m, T0 + i / 1000).island.geometry.x1 for i in range(int(CROSS_S * 1000))]
    assert x1s[0] == X1 and x1s == sorted(x1s, reverse=True)
    assert pose_at(m, T0 + SETTLE_S + EPS).island.geometry.x1 == m.target.island.geometry.x1


def numbers(pose: HeaderPose) -> list:
    """Every slot's geometry, layer alphas and shifts, and the clock's x: what a frame is drawn from."""
    out = [clock_left(pose.clock)]
    for slot in (pose.island, pose.compact):
        g = slot.geometry
        out += [g.x0, g.x1, g.top, g.h, *(v for lay in slot.layers for v in (lay.alpha, lay.dx))]
    return out


def test_two_to_one_keeps_the_compact_hidden_under_the_primarys_end_cap_until_the_move_is_over() -> None:
    m = two_to_one()
    for i in range(int(CROSS_S * 1000), int(SETTLE_S * 1000), 10):  # from the primary first reaching its place
        pose = pose_at(m, T0 + i / 1000)
        assert pose.compact.geometry.x1 <= pose.island.geometry.x1 + 3  # (the primary rings ~1 px short of it, once)
        assert pose.compact.geometry.x0 >= pose.island.geometry.x0  # inside the primary, so under it
        assert pose.compact.alpha == 0.0
    assert pose_at(m, T0 + SETTLE_S + EPS) == island(at(9))


def test_closing_everything_drops_the_compact_with_the_island_not_as_a_bare_circle() -> None:
    m = HeaderMotion(pair(at(9)), idle(at(9)), T0)
    assert pose_at(m, T0 + CROSS_S - 1e-3).compact is not None
    assert all(pose_at(m, T0 + CROSS_S + i / 1000) == replace(pose_at(m, T0 + CROSS_S + i / 1000), island=None, compact=None)
               for i in range(0, 400, 20))


def test_a_compact_closed_and_reopened_stays_there_and_never_blinks() -> None:
    m = two_to_one()
    for elapsed in (0.05, 0.14, 0.20, 0.35):
        now = T0 + elapsed
        assert pose_at(m, now).compact is not None
        reopened = follow(m, pair(at(9)), now)
        assert all(pose_at(reopened, now + i / 1000).compact is not None for i in range(int(SETTLE_S * 1000)))


def test_a_rotation_keeps_the_compacts_right_end_and_the_gap_on_every_frame() -> None:
    start, target = pair(at(9), 250.0), pair(at(9), 310.0, compact=(WIND, "alert"))
    m = HeaderMotion(start, target, T0)
    assert seen(pose_at(m, T0).compact) == seen(start.compact) and seen(pose_at(m, T0).island) == seen(start.island)
    for t in every_ms():
        pose = pose_at(m, t)
        assert pose.compact.geometry.x1 == X1
        assert pose.compact.geometry.x0 - pose.island.geometry.x1 == pytest.approx(PAIR_GAP, abs=1e-9)
    assert pose_at(m, T0 + SETTLE_S + EPS) == target


def test_a_rotation_cross_fades_the_compact_with_its_old_content_following_the_left_edge() -> None:
    start, target = pair(at(9), 250.0), pair(at(9), 310.0, compact=(WIND, "alert"))
    pose = pose_at(HeaderMotion(start, target, T0), T0 + 0.05)
    (old,) = pose.compact.below
    q = fade_progress(0.05)
    assert old.content == OPEN and 0 < old.alpha < 1 and pose.compact.alpha == pytest.approx(q)
    assert old.alpha == pytest.approx(1 - q)
    assert old.dx == pytest.approx(pose.compact.geometry.x0 - start.compact.geometry.x0)


def test_a_primary_change_with_three_active_never_empties_a_slot() -> None:
    start = pair(at(9), 250.0, primary=(RAIN, "rain"), compact=(OPEN, "door"))
    target = pair(at(9), 310.0, primary=(OPEN, "door"), compact=(WIND, "alert"))
    m = HeaderMotion(start, target, T0)
    for t in every_ms():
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
    assert tracker.pose(rotated, T0 + 1.15 + SETTLE_S + EPS) == rotated


def test_a_rotation_is_a_motion_and_a_new_look_of_the_same_pair_is_not() -> None:
    tracker = MotionTracker()
    tracker.pose(pair(at(9)), T0)
    tracker.pose(pair(at(9), compact=(replace(OPEN, keyline="#ffffff"), "door")), T0 + 1)
    assert not tracker.animating(T0 + 1)
    tracker.pose(pair(at(9), compact=(WIND, "alert")), T0 + 2)
    assert tracker.animating(T0 + 2)


# ---- the next alert slides up ------------------------------------------------------------------------------------

GARAGE_PILL = Content(prims=(), keyline="#ffffff")


def word(name: str, keyline: str = "#ff4245", x: float = 700.0) -> Content:
    return Content(prims=(T(x, 110, 52, 600, "#f3f3f3", name, anchor="ls"),), keyline=keyline, keyline_alpha=0.4)


def alert(name: str, keyline: str = "#ff4245") -> HeaderPose:
    """The lone island with `name`'s turn in it."""
    pose = island(at(9), word(name, keyline), "weather")
    return replace(pose, island=replace(pose.island, turn=name))


def paired_alert(name: str, compact=(OPEN, "door")) -> HeaderPose:
    pose = pair(at(9), primary=(word(name, x=600.0), "weather"), compact=compact)
    return replace(pose, island=replace(pose.island, turn=name))


FLOOD, GUST, HAZE = alert("Flood"), alert("Wind", "#ffb547"), alert("Fog", "#ffb547")
SLIDE = HeaderMotion(FLOOD, GUST, T0)


def placed(pose: HeaderPose) -> dict[str, tuple[float, float]]:
    """(offset, alpha) of each alert in the island: the topmost layer's offset, and the alpha of all of its layers
    (two while it cross-fades into a new geometry)."""
    found: dict[str, tuple[float, float]] = {}
    for layer in pose.island.layers:
        name = layer.content.prims[0].s
        found[name] = (layer.dy, min(1.0, layer.alpha + found.get(name, (0.0, 0.0))[1]))
    return found


def test_the_next_alert_slides_up_into_a_capsule_that_holds_still() -> None:
    tracker = MotionTracker()
    assert tracker.pose(FLOOD, T0) == FLOOD
    first = tracker.pose(GUST, T0 + 1)
    assert tracker.animating(T0 + 1) and placed(first) == {"Flood": (0.0, 1.0), "Wind": (ISLAND_H, 1.0)}
    mid = placed(pose_at(SLIDE, T0 + 0.2))
    assert -ISLAND_H < mid["Flood"][0] < 0 < mid["Wind"][0] < ISLAND_H and mid["Flood"][1] == mid["Wind"][1] == 1.0
    assert all(pose_at(SLIDE, t).island.geometry == FLOOD.island.geometry for t in every_ms())
    assert pose_at(SLIDE, T0 + SETTLE_S + EPS) == GUST
    assert placed(pose_at(SLIDE, T0 + FADE_S)) == {"Wind": (0.0, 1.0)}  # the last one has left


def test_offsets_only_move_up_and_never_pass_their_place() -> None:
    frames = [placed(pose_at(SLIDE, t)) for t in every_ms()]
    for name, end in (("Flood", -ISLAND_H), ("Wind", 0.0)):
        offsets = [frame[name][0] for frame in frames if name in frame]
        assert all(b <= a for a, b in zip(offsets, offsets[1:])) and min(offsets) >= end


def test_the_outline_cross_fades_while_the_text_stays_opaque() -> None:
    weights = [{layer.content.prims[0].s: layer.line for layer in pose_at(SLIDE, t).island.layers}
               for t in every_ms(FADE_S - 0.01)]
    out, in_ = [w["Flood"] for w in weights], [w["Wind"] for w in weights]
    assert (out[0], in_[0]) == (1.0, 0.0) and out[-1] < 0.05 and in_[-1] > 0.95
    assert all(a + b == pytest.approx(1.0) for a, b in zip(out, in_))


def test_a_sliding_alert_is_never_painted_outside_the_capsule() -> None:
    bare = replace(FLOOD.island, content=Content(prims=(), keyline="#000000"))
    capsule = island_layer(bare, (FRAME, RESERVE)).getchannel("A")
    outside = capsule.point(lambda v: 255 if v == 0 else 0)
    seen_moving = False
    for t in every_ms()[::20]:
        layer = island_layer(pose_at(SLIDE, t).island, (FRAME, RESERVE))
        assert ImageChops.multiply(layer.getchannel("A"), outside).getbbox() is None, t - T0
        light = layer.convert("L").point(lambda v: 255 if v > 150 else 0).getbbox()
        seen_moving = seen_moving or (light is not None and light[1] < 70)  # text above where it rests
    assert seen_moving


def jumped(before: dict, after: dict, step: float = ISLAND_H * 0.1) -> list[str]:
    """Names that moved further than `step`, showed up inside the capsule, or left it without going over the top."""
    found = []
    for name in before.keys() | after.keys():
        if name not in before:
            dy, alpha = after[name]
            found += [name] if alpha > 0.1 and dy < ISLAND_H - step else []
        elif name not in after:
            dy, alpha = before[name]
            found += [name] if alpha > 0.1 and dy > -ISLAND_H + step else []
        elif abs(after[name][0] - before[name][0]) > step or abs(after[name][1] - before[name][1]) > 0.1:
            found.append(name)
    return found


INTERRUPTIONS = {
    "another turn": (FLOOD, GUST, HAZE),
    "a pill rotation": (paired_alert("Flood"), paired_alert("Wind"), paired_alert("Wind", (GARAGE_PILL, "garage"))),
    "a pair forming": (FLOOD, GUST, paired_alert("Wind")),
    "the island closing": (FLOOD, GUST, idle(at(9))),
}


@pytest.mark.parametrize("after", (0.03, 0.12, 0.3))
@pytest.mark.parametrize("what", INTERRUPTIONS)
def test_a_slide_interrupted_carries_on_from_where_the_text_is(what: str, after: float) -> None:
    a, b, c = INTERRUPTIONS[what]
    first = HeaderMotion(a, b, T0)
    cut = T0 + after
    then = follow(first, c, cut)
    assert jumped(placed(pose_at(first, cut)), placed(pose_at(then, cut))) == []
    before = placed(pose_at(then, cut))
    for i in range(1, int(SETTLE_S * 1000)):
        pose = pose_at(then, cut + i / 1000)
        if pose.island is None:
            break
        now = placed(pose)
        assert jumped(before, now) == [], (i, before, now)
        before = now
    assert pose_at(then, cut + SETTLE_S + EPS) == c


def test_a_move_the_tracker_is_owed_does_not_cut_a_slide_short() -> None:
    tracker = MotionTracker()
    tracker.pose(paired_alert("Flood"), T0)
    tracker.pose(paired_alert("Wind"), T0 + 1)
    before = tracker.pose(paired_alert("Wind"), T0 + 1.1)
    after = tracker.pose(paired_alert("Wind", (GARAGE_PILL, "garage")), T0 + 1.1)  # the pill turns over mid-slide
    assert placed(after)["Wind"][0] == pytest.approx(placed(before)["Wind"][0]) != 0.0


def test_one_activity_giving_way_to_another_cross_fades_without_sliding() -> None:
    m = HeaderMotion(island(at(9), word("Rain"), "rain"), FLOOD, T0)
    assert all(dy == 0.0 for t in every_ms() for dy, _ in placed(pose_at(m, t)).values())
