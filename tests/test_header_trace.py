"""The header never teleports: per-frame traces of scripted scenarios through a real feed, on a fake clock.

Each scenario is played once and held to every invariant: the clock and the island's edges move at most one spring
step per frame, the island never blinks out and back, and each transition shows at least eight distinct frames.
"""

from dataclasses import replace
from unittest.mock import patch

import pytest

from director.card import ENCODE_FPS
from director.card.header.watch import BURST_INTERVAL_S
from director.card.header.motion import MotionTracker
from tests.header_trace import (ALERT_SCENARIOS, PAIR_SCENARIOS, SCENARIOS, alerts_paired, animating_card, off_on_off,
                                play, problems, reorder, rollover, settles, swap, width_change)

CLEAN = {"jumps": [], "blinks": [], "thin": [], "settles": [], "idle": [], "overlaps": [], "bounds": [], "pops": [], "vanishes": [], "slides": [],
         "unseen": []}
# What painting really costs: 6-31 ms in production, and more on a busy host (30 ms is the top of that, with a burst
# interval after it: a new frame about every 47 ms); the clock moves while it is done.
PAINT_COST_S = (0.03,)
PAINT_COSTS = pytest.mark.parametrize("paint_cost", ((), PAINT_COST_S), ids=("instant", "costly"))


def test_the_header_is_painted_twice_per_encoded_frame_so_every_frame_the_encoder_takes_is_a_fresh_pose():
    assert BURST_INTERVAL_S == 0.5 / ENCODE_FPS


@PAINT_COSTS
@pytest.mark.parametrize("scenario", SCENARIOS + PAIR_SCENARIOS + ALERT_SCENARIOS, ids=lambda make: make.__name__)
async def test_the_header_moves_smoothly_through_the_scenario(scenario, paint_cost):
    assert problems(await play(scenario(), paint_cost=paint_cost)) == CLEAN


@PAINT_COSTS
@pytest.mark.parametrize("feed_kind", ("np", "overlay"))
@pytest.mark.parametrize("scenario", (off_on_off, rollover, animating_card, reorder, *PAIR_SCENARIOS, alerts_paired),
                         ids=lambda make: make.__name__)
async def test_every_feed_kind_moves_the_header_smoothly_too(scenario, feed_kind, paint_cost):
    if scenario is animating_card and feed_kind == "overlay":
        pytest.skip("a header-only stream has no card to animate")
    assert problems(await play(scenario(), feed_kind, paint_cost)) == CLEAN


@pytest.mark.parametrize("scenario", (rollover, swap), ids=lambda make: make.__name__)
async def test_the_island_never_disappears_while_it_is_only_changing(scenario):
    trace = await play(scenario())
    after_first = [tk for tk in trace.ticks if tk.t > trace.moves[0] + 0.1]
    assert after_first and all(tk.visible for tk in after_first)


async def test_settles_catches_a_header_frozen_part_way_through_a_width_change():
    """A feed that stops repainting 0.2 s into the island's resize leaves it mid-lerp, opaque and unfaded: only a
    comparison with the target pose (geometry, clock x) sees that."""

    def gives_up_early(self, now):
        return self._motion is not None and now < self._motion.t0 + 0.2

    with patch.object(MotionTracker, "animating", gives_up_early):
        trace = await play(width_change())
    assert any("not the target pose" in found for found in settles(trace))


# ---- the pops invariant catches what it is for --------------------------------------------------------------------

from tests.header_trace import Tick, Trace, blinks, pops, slides, unseen, vanishes  # noqa: E402

W = 600.0  # a primary's width at rest


def tick(t, island=None, compact=None, alpha=1.0, calpha=1.0, capsule=1.0) -> Tick:
    """A painted frame: `island` / `compact` are (x0, x1) or None; `capsule` is the island's opacity as a whole."""
    x0, x1 = island or (None, None)
    cx0, cx1 = compact or (None, None)
    return Tick(t, 0, None, x0, x1, alpha if island else None, island is not None, True, cx0, cx1,
                calpha if compact else None, compact is not None, False,
                capsule if island else None, 1.0 if compact else None)


def test_vanishes_catches_an_island_removed_while_its_capsule_is_opaque_however_faded_its_content() -> None:
    gone = Trace(painted=[tick(0.0, (300, 300 + W)), tick(0.1, (300, 300 + W), alpha=0.0), tick(0.2)])
    assert any("vanished" in p for p in vanishes(gone))
    narrow = Trace(painted=[tick(0.0, (300, 300 + W)), tick(0.3, (300, 300 + 200), alpha=0.0), tick(0.4)])
    assert any("vanished" in p for p in vanishes(narrow))  # a part-grown capsule at full opacity is seen going


def test_vanishes_lets_an_island_go_once_its_whole_capsule_has_faded() -> None:
    faded = Trace(painted=[tick(0.0, (300, 300 + W)), tick(0.3, (300, 300 + 200), alpha=0.0, capsule=0.0), tick(0.4)])
    assert vanishes(faded) == []


def test_blinks_catches_an_island_that_goes_while_opaque_and_returns_but_not_one_that_faded_out_first() -> None:
    def ticks(capsule):
        return Trace(ticks=[tick(0.0, (300, 900), capsule=capsule), tick(0.5), tick(0.9, (300, 900))])

    assert blinks(ticks(1.0)) and blinks(ticks(0.0)) == []


def test_pops_catches_a_compact_that_appears_away_from_the_primarys_end_cap() -> None:
    loose = Trace(painted=[tick(0.0, (300, 1024)), tick(0.1, (300, 900), (876, 1024), calpha=0.0)])
    assert any("tucked" in p for p in pops(loose))


def test_pops_lets_a_compact_appear_tucked_under_the_primarys_end_cap() -> None:
    tucked = Trace(painted=[tick(0.0, (300, 1024)), tick(0.1, (300, 1024), (876, 1024), calpha=0.0)])
    assert pops(tucked) == []


def sliding(*frames: tuple) -> Trace:
    """Painted frames 33 ms apart, each a tuple of (title, dy, alpha) layers, with a swap at the start."""
    return Trace(painted=[replace(tick(i / 30, (300, 900)), layers=layers) for i, layers in enumerate(frames)],
                 swaps=(0.0,))


def test_slides_lets_one_alert_leave_over_the_top_as_the_next_comes_up_from_below() -> None:
    share = (0.0, 0.2, 0.4, 0.6, 0.8, 0.95)
    frames = [(("Wind", -148 * p, 1.0), ("Fog", 148 * (1 - p), 1.0)) for p in share]
    trace = sliding((("Wind", 0.0, 1.0),), *frames, (("Fog", 0.0, 1.0),))
    assert slides(trace) == [] and unseen(trace) == []


def test_slides_catches_a_hard_cut_and_a_layer_that_jumps() -> None:
    assert len(slides(sliding((("Wind", 0.0, 1.0),), (("Fog", 0.0, 1.0),)))) == 2
    assert slides(sliding((("Wind", 0.0, 1.0),), (("Wind", -140.0, 1.0), ("Fog", 148.0, 1.0))))


def test_unseen_catches_a_frame_with_no_alert_in_its_place() -> None:
    assert unseen(sliding((("Wind", -100.0, 1.0), ("Fog", 148.0, 1.0))))
    assert unseen(sliding((("Wind", 0.0, 0.2), ("Fog", 0.0, 0.2))))
