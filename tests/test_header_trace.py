"""The header never teleports: per-frame traces of scripted scenarios through a real feed, on a fake clock.

Each scenario is played once and held to every invariant: the clock and the island's edges move at most one eased
step per frame, the island never blinks out and back, and each transition shows at least four distinct frames.
"""

import pytest

from tests.header_trace import SCENARIOS, animating_card, off_on_off, play, problems, reorder, rollover, swap

CLEAN = {"jumps": [], "blinks": [], "thin": [], "settles": [], "idle": []}
# What painting really costs: 6-31 ms in production, and more on a busy host; the clock moves while it is done.
PAINT_COST_S = (0.04, 0.062, 0.08, 0.05, 0.071)


@pytest.mark.parametrize("paint_cost", ((), PAINT_COST_S), ids=("instant", "costly"))
@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda make: make.__name__)
async def test_the_header_moves_smoothly_through_the_scenario(scenario, paint_cost):
    assert problems(await play(scenario(), paint_cost=paint_cost)) == CLEAN


@pytest.mark.parametrize("feed_kind", ("np", "overlay"))
@pytest.mark.parametrize("scenario", (off_on_off, rollover, animating_card, reorder), ids=lambda make: make.__name__)
async def test_every_feed_kind_moves_the_header_smoothly_too(scenario, feed_kind):
    if scenario is animating_card and feed_kind == "overlay":
        pytest.skip("a header-only stream has no card to animate")
    assert problems(await play(scenario(), feed_kind, PAINT_COST_S)) == CLEAN


@pytest.mark.parametrize("scenario", (rollover, swap), ids=lambda make: make.__name__)
async def test_the_island_never_disappears_while_it_is_only_changing(scenario):
    trace = await play(scenario())
    after_first = [tk for tk in trace.ticks if tk.t > trace.moves[0] + 0.1]
    assert after_first and all(tk.visible for tk in after_first)
