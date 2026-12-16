"""Activities reach the feeds: a header-only repaint at most once a second, nothing for unrelated entities, and
edits to the list taking effect live."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from PIL import Image

from director.activities.board import ActivityBoard
from director.activities.model import Activity
from director.card.feed import CardFeed, FeedDeps
from director.card.header.renderer import HeaderedRenderer
from director.card.header.motion import DURATION_S
from director.card.header.watch import BURST_INTERVAL_S
from director.card.header.source import ActivityHeader
from director.card.header_feed import HeaderFeed, TransparentOverlay
from director.card.np_feed import NowPlayingFeed, NpFeedDeps
from director.card.render import RenderResult
from director.map_tiles import MapTiles
from tests.fakes import FakeClock, settle
from tests.test_card_feed import SOURCE, T0, FakeHa, FakeRenderer, ent
from tests.test_np_feed import PLAYING, FakeLive

TZ = ZoneInfo("America/New_York")
START = datetime(2026, 12, 7, 2, 14, 5, tzinfo=timezone.utc)
# One transition's repaints: a burst paint every BURST_INTERVAL_S for DURATION_S, plus a few for its start and end.
# Far below the ~60 a stuck-in-burst feed would make in the test's 2 s, whatever ENCODE_FPS is.
TRANSITION_REPAINTS = math.ceil(DURATION_S / BURST_INTERVAL_S) + 4


def garage(enabled: bool = True) -> Activity:
    return Activity(id="garage", name="Garage", enabled=enabled, entity="cover.garage",
                    template={"type": "text", "title": "Garage door open", "subtitle": "state"},
                    active_when={"type": "ha_state", "entity_id": "cover.garage", "match": {"equals": "open"},
                                 "hold_after_min": 5, "max_min": None})


class BigInner(FakeRenderer):
    """FakeRenderer, but with a frame big enough to paint a header on."""

    def render(self, *args, **kwargs):
        return replace(super().render(*args, **kwargs), image=Image.new("RGB", (544, 544), (30, 30, 40)))


class Counting(HeaderedRenderer):
    """A HeaderedRenderer that counts its header repaints."""

    def __init__(self, inner, source, clock=None) -> None:
        super().__init__(inner, source, clock)
        self.repaints = 0

    def repaint(self, now):
        self.repaints += 1
        return super().repaint(now)


class Rig:
    def __init__(self, clock: FakeClock, ha: FakeHa, activities: list[Activity]) -> None:
        self.clock, self.ha, self.activities = clock, ha, activities
        ha.data = {**ha.data, "cover.garage": ent("closed")}
        self.board = ActivityBoard(lambda: tuple(self.activities), ha)
        self.inner = BigInner()

    def renderer(self, inner=None) -> Counting:
        return Counting(self.inner if inner is None else inner, ActivityHeader(TZ, self.board), self.clock)

    def open_door(self, **attrs) -> None:
        self.ha.change("cover.garage", ent("open", **attrs))


@pytest.fixture
async def card():
    clock, ha = FakeClock(T0), FakeHa()
    rig = Rig(clock, ha, [garage()])
    renderer = rig.renderer()
    deps = FeedDeps(renderer=renderer, ha=ha, images=None, tiles=None, clock=clock,
                    map_tiles=MapTiles("https://t/{z}/{x}/{y}", "a"), api_key=None)
    feed = CardFeed(SOURCE, deps)
    await feed.start()
    yield rig, feed, renderer
    await feed.stop()


async def test_ten_updates_in_a_second_cost_at_most_two_header_repaints_and_no_full_render(card):
    rig, _, renderer = card
    rig.open_door()
    await rig.clock.advance(1)  # the island's transition (its own burst of repaints) is over
    settled = renderer.repaints
    for i in range(10):
        rig.open_door(n=i)
        await rig.clock.advance(0.09)
    await rig.clock.advance(2)
    assert len(rig.inner.calls) == 1  # the first frame: the inner card never ran again
    assert 1 <= renderer.repaints - settled <= 2  # one for the burst, then at most one past the first second
    burst = renderer.repaints
    await rig.clock.advance(5)
    assert renderer.repaints == burst  # and it settles


async def test_an_entity_no_activity_or_card_reads_produces_no_frame(card):
    rig, _, renderer = card
    rig.ha.change("sensor.other", ent("y"))
    await rig.clock.advance(3)
    assert len(rig.inner.calls) == 1 and renderer.repaints == 0


async def test_a_change_to_the_card_still_renders_the_whole_frame(card):
    rig, _, renderer = card
    rig.ha.change("sensor.pin", ent("1234"))
    await rig.clock.advance(1)
    assert len(rig.inner.calls) == 2 and renderer.repaints == 0


async def test_an_edit_to_the_activities_list_takes_effect_without_a_restart(card):
    rig, feed, renderer = card
    rig.open_door()
    await rig.clock.advance(2)
    before, repaints = feed.frame_bytes(), renderer.repaints
    rig.activities = [garage(enabled=False)]  # what a saved edit does to the provider's answer
    rig.board.edited()
    await rig.clock.advance(2)
    assert repaints < renderer.repaints <= repaints + TRANSITION_REPAINTS and len(rig.inner.calls) == 1  # one transition's worth
    assert feed.frame_bytes() != before  # the island is gone


async def test_a_card_without_a_header_never_asks_for_repaints():
    clock, ha = FakeClock(T0), FakeHa()
    plain = FakeRenderer()
    deps = FeedDeps(renderer=plain, ha=ha, images=None, tiles=None, clock=clock,
                    map_tiles=MapTiles("https://t/{z}/{x}/{y}", "a"), api_key=None)
    feed = CardFeed(SOURCE, deps)
    await feed.start()
    try:
        await clock.advance(5)
        assert len(plain.calls) == 1
    finally:
        await feed.stop()


async def test_now_playing_repaints_only_the_header_for_an_activity():
    clock, live, ha = FakeClock(START), FakeLive(), FakeHa()
    live.states["den"] = PLAYING
    rig = Rig(clock, ha, [garage()])
    inner = SpyNp()
    renderer = rig.renderer(inner)
    feed = NowPlayingFeed("den", NpFeedDeps(renderer=renderer, live=live, clock=clock))
    await feed.start()
    try:
        rig.open_door()
        await clock.advance(1.2)
        assert inner.calls == 1 and renderer.repaints >= 1
        painted = renderer.repaints
        rig.activities = []
        rig.board.edited()
        await clock.advance(1.2)
        assert inner.calls == 1 and renderer.repaints > painted
    finally:
        await feed.stop()


async def test_a_header_only_stream_repaints_for_an_activity_and_not_for_an_unrelated_entity():
    clock, ha = FakeClock(START), FakeHa()
    rig = Rig(clock, ha, [garage()])
    renderer = rig.renderer(TransparentOverlay())
    feed = HeaderFeed(renderer, clock)
    await feed.start()
    try:
        before = feed.frame_bytes()
        ha.change("sensor.other", ent("y"))
        await clock.advance(2)
        assert renderer.repaints == 0
        rig.open_door()
        await clock.advance(2)
        assert renderer.repaints >= 1 and feed.frame_bytes() != before
    finally:
        await feed.stop()


class SpyNp:
    def __init__(self) -> None:
        self.calls = 0
        self.fail = False

    def render(self, state, now, *, artwork, device, icon=None):
        if self.fail:
            raise RuntimeError("render failed")
        self.calls += 1
        return RenderResult(Image.new("RGB", (544, 544), (30, 30, 40)), None, ())


async def test_an_activity_change_does_not_hide_a_failing_card_render(card):
    rig, feed, renderer = card
    rig.inner.fail = RuntimeError("tile decode")
    rig.ha.change("sensor.pin", ent("1234"))
    await rig.clock.advance(1)
    with pytest.raises(RuntimeError):
        feed.frame_bytes()
    rig.open_door()
    await rig.clock.advance(2)
    with pytest.raises(RuntimeError):  # the repaint did not serve the last good frame over the error
        feed.frame_bytes()
    rig.inner.fail = None
    rig.open_door(n=2)
    await rig.clock.advance(2)
    feed.frame_bytes()  # a full render was attempted and recovered


async def test_now_playing_does_not_hide_a_failing_render_behind_an_activity_change():
    clock, live, ha = FakeClock(START), FakeLive(), FakeHa()
    live.states["den"] = PLAYING
    rig = Rig(clock, ha, [garage()])
    inner = SpyNp()
    feed = NowPlayingFeed("den", NpFeedDeps(renderer=rig.renderer(inner), live=live, clock=clock))
    await feed.start()
    try:
        inner.fail = True
        live.notify("den")
        await clock.advance(1)
        with pytest.raises(RuntimeError):
            feed.frame_bytes()
        rig.open_door()
        await clock.advance(2)
        with pytest.raises(RuntimeError):
            feed.frame_bytes()
    finally:
        await feed.stop()


async def test_a_transition_starts_at_once_even_just_after_another_repaint(card):
    """The 1 Hz throttle is for updates within an activity; the change that starts a transition is never held."""
    rig, feed, renderer = card
    rig.ha.change("sensor.pin", ent("9"))  # a full render, which counts as a header paint too
    await rig.clock.advance(0.5)
    before = feed.frame_bytes()
    rig.open_door()
    await rig.clock.advance(BURST_INTERVAL_S + 0.01)
    assert feed.frame_bytes() != before  # the island's first frame, not a second later


async def test_a_transition_repaints_at_the_burst_rate_for_its_400_ms_and_then_stops(card):
    rig, _, renderer = card
    rig.open_door()
    await rig.clock.advance(0.01)
    start = renderer.repaints
    await rig.clock.advance(0.4)
    assert renderer.repaints - start >= 4  # the plan's four frames in 400 ms
    await rig.clock.advance(0.5)
    settled = renderer.repaints
    await rig.clock.advance(5)
    assert renderer.repaints == settled and len(rig.inner.calls) == 1


# ---- the now playing activity: the bar moves, so the header repaints ----------------------------------------------

NP_ENTITY = "now_playing.atv_den"


def np_activity() -> Activity:
    return Activity(id="np", name="Now playing", enabled=True, entity=NP_ENTITY, template={"type": "now_playing"})


def np_player(state: str) -> "EntityData":
    return ent(state, title="Blue in Green", artist="Miles Davis", position=0.0, duration=3600.0, updated_at=START,
               artwork_hash=None, artwork=None, icon=None)


async def np_feed(state: str):
    """A header-only stream (no clock digits to roll over) with the now playing activity on show."""
    clock, ha = FakeClock(START), FakeHa()
    ha.data = {**ha.data, NP_ENTITY: np_player(state)}
    rig = Rig(clock, ha, [np_activity()])
    renderer = Counting(TransparentOverlay(), ActivityHeader(TZ, rig.board, clock=False), clock)
    feed = HeaderFeed(renderer, clock)
    await feed.start()
    await clock.advance(2)  # the island's own transition is over
    return clock, renderer, feed


async def test_a_playing_item_repaints_the_header_as_its_bar_moves():
    clock, renderer, feed = await np_feed("playing")
    try:
        settled = renderer.repaints
        await clock.advance(60)  # a step of the bar is a few seconds on an hour-long item
        assert renderer.repaints - settled >= 5
    finally:
        await feed.stop()


async def test_a_paused_item_costs_no_repaints():
    clock, renderer, feed = await np_feed("paused")
    try:
        settled = renderer.repaints
        await clock.advance(120)
        assert renderer.repaints - settled == 2  # the two minutes that turned, and nothing for the bar
    finally:
        await feed.stop()
