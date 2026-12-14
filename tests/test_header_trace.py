"""The header never teleports: per-frame traces of scripted scenarios through a real feed, on a fake clock.

Each scenario is played once and held to every invariant: the clock and the island's edges move at most one eased
step per frame, the island never blinks out and back, and each transition shows at least four distinct frames.
"""

from unittest.mock import patch

import pytest

from director.card.header.motion import MotionTracker
from tests.header_trace import (PAIR_SCENARIOS, SCENARIOS, animating_card, off_on_off, play, problems, reorder, rollover,
                                settles, swap, width_change)

# Until the motion model moves the compact (it pops in after the move, and out when it starts), every scenario that
# shows two at once fails: the compact appears at full width or leaves at full alpha, and blinks across a change.
UNMOVED = pytest.mark.xfail(strict=True, reason="the motion does not move the compact yet")


def _pending(*scenarios):
    return tuple(pytest.param(s, marks=UNMOVED, id=s.__name__) if s in (swap, reorder, *PAIR_SCENARIOS)
                 else pytest.param(s, id=s.__name__) for s in scenarios)


CLEAN = {"jumps": [], "blinks": [], "thin": [], "settles": [], "idle": [], "gaps": [], "pops": []}
# What painting really costs: 6-31 ms in production, and more on a busy host; the clock moves while it is done.
PAINT_COST_S = (0.04,)
PAINT_COSTS = pytest.mark.parametrize("paint_cost", ((), PAINT_COST_S), ids=("instant", "costly"))


@PAINT_COSTS
@pytest.mark.parametrize("scenario", _pending(*SCENARIOS, *PAIR_SCENARIOS))
async def test_the_header_moves_smoothly_through_the_scenario(scenario, paint_cost):
    assert problems(await play(scenario(), paint_cost=paint_cost)) == CLEAN


@PAINT_COSTS
@pytest.mark.parametrize("feed_kind", ("np", "overlay"))
@pytest.mark.parametrize("scenario", _pending(off_on_off, rollover, animating_card, reorder))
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
