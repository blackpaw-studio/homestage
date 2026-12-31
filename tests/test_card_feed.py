"""CardFeed: keeps the latest card frame current on HA changes, arrivals and a 30 s refresh."""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from types import MappingProxyType

import pytest
from PIL import Image

from director.card.feed import MIN_RENDER_INTERVAL_S, MINUTE_MARGIN_S, REFRESH_S, CardFeed, FeedDeps
from director.card.render import RenderResult
from director.ha import EntityData
from director.map_tiles import MapTiles
from director.rules import Card, CardField, CardMap, CardSource
from tests.fakes import FakeClock, settle

T0 = datetime(2026, 12, 6, 0, 30, tzinfo=timezone.utc)
TEMPLATE = "https://tiles.example/{z}/{x}/{y}.png"
SOURCE = CardSource(id="delivery", name="Delivery", kind="card", card=Card(
    title="Delivery", fields=(CardField(label="PIN", entity_id="sensor.pin"),),
    image_entity="image.courier", map=CardMap(tracker_entity="device_tracker.courier")))


def ent(state: str, **attributes) -> EntityData:
    return EntityData(state, MappingProxyType(attributes))


class FakeHa:
    def __init__(self) -> None:
        self.connected = True
        self.home = (41.033645, -122.4288)
        self.data = {"sensor.pin": ent("4471"), "sensor.other": ent("x"),
                     "device_tracker.courier": ent("not_home", latitude=41.0436, longitude=-122.4188),
                     "image.courier": ent("t1")}
        self.listeners = []

    def entity(self, entity_id):
        return self.data.get(entity_id) if self.connected else None

    def add_listener(self, listener):
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)

    def change(self, entity_id, value: EntityData) -> None:
        self.data = {**self.data, entity_id: value}
        for listener in list(self.listeners):
            listener()

    def disconnect(self) -> None:
        self.connected = False
        for listener in list(self.listeners):
            listener()


@dataclass
class FakeRenderer:
    calls: list = field(default_factory=list)
    missing: tuple = ()
    fail: Exception | None = None
    animate_frames: int = 0  # how many more renders report `animating`

    def render(self, card, ha, now, *, image, tile, map_tiles, api_key, motion=None, image_at=None):
        if self.fail is not None:
            raise self.fail
        tiles = [tile(*t) for t in self.missing]
        self.calls.append({"now": now, "connected": ha.connected, "image": image, "tiles": tiles,
                           "pin": ha.entity("sensor.pin"), "motion": motion, "image_at": image_at})
        missing = tuple(t for t, img in zip(self.missing, tiles) if img is None)
        animating = self.animate_frames > 0
        self.animate_frames = max(0, self.animate_frames - 1)
        return RenderResult(Image.new("RGB", (4, 4), (len(self.calls), 0, 0)), None, missing,
                            motion=("motion", len(self.calls)), animating=animating)


class FakeTiles:
    def __init__(self) -> None:
        self.store: dict = {}
        self.requests: list = []
        self.gate = asyncio.Event()
        self.result: Image.Image | None = Image.new("RGB", (256, 256))

    def cached(self, template, z, x, y, key):
        return self.store.get((z, x, y))

    async def get(self, template, z, x, y, key):
        self.requests.append((z, x, y))
        await self.gate.wait()
        if self.result is not None:
            self.store[(z, x, y)] = self.result
        return self.result


class FakeImages:
    def __init__(self) -> None:
        self.requests: list = []
        self.gate = asyncio.Event()
        self.result = Image.new("RGB", (8, 8), (9, 9, 9))

    async def get(self, entity_id, state_key):
        self.requests.append((entity_id, state_key))
        await self.gate.wait()
        return self.result


@pytest.fixture
async def env():
    clock, ha, renderer, tiles, images = FakeClock(T0), FakeHa(), FakeRenderer(), FakeTiles(), FakeImages()
    deps = FeedDeps(renderer=renderer, ha=ha, images=images, tiles=tiles, clock=clock,
                    map_tiles=MapTiles(TEMPLATE, "a"), api_key=None)
    feed = CardFeed(SOURCE, deps)
    yield feed, clock, ha, renderer, tiles, images
    await feed.stop()


async def test_start_renders_the_first_frame_at_once_without_waiting_on_fetches(env):
    feed, _, _, renderer, tiles, images = env
    renderer.missing = ((15, 1, 2),)
    await feed.start()
    assert len(renderer.calls) == 1 and renderer.calls[0]["image"] is None and renderer.calls[0]["tiles"] == [None]
    assert feed.frame_bytes() == Image.new("RGB", (4, 4), (1, 0, 0)).tobytes()
    await settle()
    assert tiles.requests == [(15, 1, 2)] and images.requests == [("image.courier", "t1")]


async def test_a_tile_arrival_re_renders_with_the_tile(env):
    feed, clock, _, renderer, tiles, _ = env
    renderer.missing = ((15, 1, 2),)
    await feed.start()
    tiles.gate.set()
    await clock.advance(MIN_RENDER_INTERVAL_S)
    assert len(renderer.calls) == 2 and renderer.calls[1]["tiles"][0] is not None


async def test_a_blank_tile_does_not_re_render(env):
    feed, _, _, renderer, tiles, _ = env
    renderer.missing = ((15, 1, 2),)
    tiles.result = None
    await feed.start()
    tiles.gate.set()
    await settle()
    assert len(renderer.calls) == 1


async def test_an_image_arrival_re_renders_with_the_picture(env):
    feed, clock, _, renderer, _, images = env
    await feed.start()
    images.gate.set()
    await clock.advance(MIN_RENDER_INTERVAL_S)
    assert len(renderer.calls) == 2 and renderer.calls[1]["image"] is images.result


async def test_a_new_image_state_refetches_the_picture(env):
    feed, clock, ha, renderer, _, images = env
    images.gate.set()
    await feed.start()
    await clock.advance(MIN_RENDER_INTERVAL_S)
    ha.change("image.courier", ent("t2"))
    await clock.advance(MIN_RENDER_INTERVAL_S)
    assert images.requests == [("image.courier", "t1"), ("image.courier", "t2")]


async def test_an_attribute_change_of_a_referenced_entity_re_renders(env):
    feed, clock, ha, renderer, _, images = env
    images.gate.set()
    await feed.start()
    await clock.advance(MIN_RENDER_INTERVAL_S)
    before = len(renderer.calls)
    ha.change("device_tracker.courier", ent("not_home", latitude=41.053554, longitude=-122.4188))
    await clock.advance(MIN_RENDER_INTERVAL_S)
    assert len(renderer.calls) == before + 1


async def test_an_unrelated_change_does_not_re_render(env):
    feed, _, ha, renderer, _, images = env
    images.gate.set()
    await feed.start()
    await settle()
    before = len(renderer.calls)
    ha.change("sensor.other", ent("y"))
    ha.change("sensor.pin", ent("4471"))  # same value: no visible change
    await settle()
    assert len(renderer.calls) == before


async def test_it_re_renders_every_30_seconds_with_the_current_time(env):
    feed, clock, _, renderer, _, images = env
    images.gate.set()
    await feed.start()
    await clock.advance(MIN_RENDER_INTERVAL_S)
    before = len(renderer.calls)
    await clock.advance(REFRESH_S - 1)
    assert len(renderer.calls) == before
    await clock.advance(1)
    assert len(renderer.calls) == before + 1
    assert renderer.calls[-1]["now"] == clock.now()


async def test_it_re_renders_as_the_minute_turns_so_the_clock_is_never_a_minute_behind():
    clock, renderer, images = FakeClock(T0 + timedelta(seconds=45)), FakeRenderer(), FakeImages()
    images.gate.set()
    deps = FeedDeps(renderer=renderer, ha=FakeHa(), images=images, tiles=FakeTiles(), clock=clock,
                    map_tiles=MapTiles(TEMPLATE, "a"), api_key=None)
    feed = CardFeed(SOURCE, deps)
    await feed.start()
    try:
        await clock.advance(15 + MINUTE_MARGIN_S)  # 0:31:00 and a hair, well before the 30 s refresh
        assert renderer.calls[-1]["now"].minute == 31
    finally:
        await feed.stop()


async def test_a_disconnect_re_renders_in_the_waiting_state(env):
    feed, clock, ha, renderer, _, images = env
    images.gate.set()
    await feed.start()
    await clock.advance(MIN_RENDER_INTERVAL_S)
    ha.disconnect()
    await clock.advance(MIN_RENDER_INTERVAL_S)
    assert renderer.calls[-1]["connected"] is False


async def test_a_render_failure_reaches_the_consumer(env):
    feed, clock, _, renderer, _, images = env
    images.gate.set()
    await feed.start()
    await settle()
    renderer.fail = RuntimeError("font missing")
    await clock.advance(REFRESH_S)
    with pytest.raises(RuntimeError, match="font missing"):
        feed.frame_bytes()


async def test_a_failing_first_render_raises_from_start(env):
    feed, _, _, renderer, _, _ = env
    renderer.fail = RuntimeError("boom")
    with pytest.raises(RuntimeError):
        await feed.start()


async def test_stop_removes_the_listener_and_ends_refreshes(env):
    feed, clock, ha, renderer, _, images = env
    images.gate.set()
    await feed.start()
    await settle()
    await feed.stop()
    assert ha.listeners == []
    before = len(renderer.calls)
    await clock.advance(REFRESH_S * 3)
    assert len(renderer.calls) == before


async def test_a_missing_picture_is_asked_for_again_on_the_next_render(env):
    feed, clock, _, renderer, _, images = env
    images.result = None
    images.gate.set()
    await feed.start()
    await settle()
    await clock.advance(REFRESH_S)
    assert images.requests == [("image.courier", "t1"), ("image.courier", "t1")]


async def test_a_failing_picture_fetch_is_asked_for_again_on_the_next_render(env):
    feed, clock, _, renderer, _, images = env

    async def boom(entity_id, state_key):
        images.requests.append((entity_id, state_key))
        raise RuntimeError("socket gone")

    images.get = boom
    await feed.start()
    await settle()
    await clock.advance(REFRESH_S)
    assert images.requests == [("image.courier", "t1"), ("image.courier", "t1")]


def _pin(i: int) -> EntityData:
    return ent(str(1000 + i))


async def test_a_burst_of_changes_coalesces_into_one_render_after_the_interval(env):
    feed, clock, ha, renderer, _, _ = env
    await feed.start()
    await settle()
    for i in range(5):
        ha.change("sensor.pin", _pin(i))
    await settle()
    assert len(renderer.calls) == 1
    await clock.advance(MIN_RENDER_INTERVAL_S)
    assert len(renderer.calls) == 2
    assert renderer.calls[-1]["pin"].state == "1004"


async def test_a_chatty_sensor_renders_at_most_once_per_interval(env):
    feed, clock, ha, renderer, _, _ = env
    await feed.start()
    await settle()
    for i in range(20):  # a change every 0.1 s for 2 s
        ha.change("sensor.pin", _pin(i))
        await clock.advance(0.1)
    await clock.advance(MIN_RENDER_INTERVAL_S)
    renders = len(renderer.calls) - 1
    assert renders <= 2 / MIN_RENDER_INTERVAL_S + 1
    assert renderer.calls[-1]["pin"].state == "1019"  # the last change is never lost


async def test_a_lone_change_after_a_quiet_spell_renders_at_once(env):
    feed, clock, ha, renderer, _, _ = env
    await feed.start()
    await clock.advance(MIN_RENDER_INTERVAL_S * 4)
    before = len(renderer.calls)
    ha.change("sensor.pin", _pin(1))
    await settle()
    assert len(renderer.calls) == before + 1


async def test_while_animating_it_renders_every_frame_and_passes_the_motion_back(env):
    feed, clock, _, renderer, _, images = env
    images.gate.set()
    renderer.animate_frames = 4
    await feed.start()
    await clock.advance(MIN_RENDER_INTERVAL_S * 4)
    assert len(renderer.calls) == 5
    assert [c["motion"] for c in renderer.calls] == [None] + [("motion", i) for i in range(1, 5)]
    gaps = [(b["now"] - a["now"]).total_seconds() for a, b in zip(renderer.calls, renderer.calls[1:])]
    assert gaps == [MIN_RENDER_INTERVAL_S] * 4


async def test_once_settled_it_stops_rendering(env):
    feed, clock, _, renderer, _, images = env
    images.gate.set()
    renderer.animate_frames = 2
    await feed.start()
    await clock.advance(MIN_RENDER_INTERVAL_S * 2)
    settled = len(renderer.calls)
    await clock.advance(REFRESH_S - MIN_RENDER_INTERVAL_S * 2 - 1)
    assert len(renderer.calls) == settled



# ---- camera stills ------------------------------------------------------------------------------

CAMERA_SOURCE = CardSource(id="print", name="Print", kind="card", card=Card(
    title="Print", fields=(CardField(label="Done", entity_id="sensor.pin"),), image_entity="camera.printer"))


class FakeCamera:
    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.ok = True
        self.fetched_at: list[float] = []
        self.gate: asyncio.Event | None = None
        self.running = 0
        self.max_running = 0

    async def snapshot(self, entity_id):
        assert entity_id == "camera.printer"
        self.fetched_at.append(self.clock.monotonic())
        self.running += 1
        self.max_running = max(self.max_running, self.running)
        try:
            if self.gate is not None:
                await self.gate.wait()
            return Image.new("RGB", (8, 8), (len(self.fetched_at), 0, 0)) if self.ok else None
        finally:
            self.running -= 1


@pytest.fixture
async def camera_env():
    clock, ha, renderer, images = FakeClock(T0), FakeHa(), FakeRenderer(), FakeImages()
    camera = FakeCamera(clock)
    ha.data = {**ha.data, "camera.printer": ent("idle")}
    deps = FeedDeps(renderer=renderer, ha=ha, images=images, tiles=None, clock=clock,
                    map_tiles=MapTiles(TEMPLATE, "a"), api_key=None, camera=camera)
    feed = CardFeed(CAMERA_SOURCE, deps)
    yield feed, clock, renderer, camera, images
    await feed.stop()


async def test_a_camera_card_fetches_a_still_every_five_seconds_and_renders_each(camera_env):
    feed, clock, renderer, camera, images = camera_env
    await feed.start()
    await clock.advance(10)
    assert camera.fetched_at == [0.0, 5.0, 10.0]
    assert images.requests == []  # a camera never goes through the state-keyed image path
    assert renderer.calls[0]["image"] is None  # the first frame does not wait for the still
    last = renderer.calls[-1]
    assert last["image"].getpixel((0, 0))[0] == 3 and last["image_at"] == clock.now()


async def test_a_slow_fetch_is_never_overlapped(camera_env):
    feed, clock, _, camera, _ = camera_env
    camera.gate = asyncio.Event()
    await feed.start()
    await clock.advance(30)
    assert camera.max_running == 1 and len(camera.fetched_at) == 1


async def test_after_a_minute_of_failures_the_card_renders_without_the_image(camera_env):
    feed, clock, renderer, camera, _ = camera_env
    await feed.start()
    await clock.advance(5)
    assert renderer.calls[-1]["image"] is not None
    camera.ok = False
    await clock.advance(59)
    assert renderer.calls[-1]["image"] is not None  # still inside the keep window
    await clock.advance(6)
    assert renderer.calls[-1]["image"] is None and renderer.calls[-1]["image_at"] is None


async def test_an_image_card_never_polls(env):
    feed, clock, _, _, _, images = env
    images.gate.set()
    await feed.start()
    await clock.advance(20)
    assert images.requests == [("image.courier", "t1")]


@pytest.mark.parametrize("changed", ("briefing.forecast", "briefing.air_quality", "briefing.day"))
async def test_a_briefing_card_rerenders_when_any_of_its_reports_changes_and_every_minute(changed):
    from director.activities.router import RoutedHa

    class Report:
        def __init__(self) -> None:
            self.value = ent("1")
            self.listeners = []

        def entity(self, entity_id):
            return self.value

        def add_listener(self, listener):
            self.listeners.append(listener)
            return lambda: self.listeners.remove(listener)

    reports = {name: Report() for name in ("briefing.forecast", "briefing.air_quality", "briefing.day")}
    clock, renderer = FakeClock(T0), FakeRenderer()
    card = Card(title="Morning", layout="briefing", briefing={"temperature_unit": "celsius"})
    deps = FeedDeps(renderer=renderer, ha=RoutedHa(FakeHa(), reports), images=FakeImages(), tiles=FakeTiles(),
                    clock=clock, map_tiles=MapTiles(TEMPLATE, "a"), api_key=None)
    feed = CardFeed(CardSource(id="morning", name="Morning", kind="card", card=card), deps)
    try:
        await feed.start()
        reports[changed].value = ent("2")
        for listener in list(reports[changed].listeners):
            listener()
        await clock.advance(MIN_RENDER_INTERVAL_S + 1)
        assert len(renderer.calls) == 2
        await clock.advance(60)
        assert len(renderer.calls) > 2  # the minute turned
    finally:
        await feed.stop()


async def test_an_agenda_card_rerenders_when_agenda_today_changes_and_every_minute():
    from director.activities.router import RoutedHa

    class Agenda:
        """The poller's face: an entity, and listeners it calls on a change."""

        def __init__(self) -> None:
            self.value = ent("1", events=[])
            self.listeners = []

        def entity(self, entity_id):
            return self.value

        def add_listener(self, listener):
            self.listeners.append(listener)
            return lambda: self.listeners.remove(listener)

    clock, ha, renderer, agenda = FakeClock(T0), FakeHa(), FakeRenderer(), Agenda()
    source = CardSource(id="agenda", name="Agenda", kind="card", card=Card(title="Agenda", layout="agenda"))
    deps = FeedDeps(renderer=renderer, ha=RoutedHa(ha, {"agenda.today": agenda}), images=FakeImages(),
                    tiles=FakeTiles(), clock=clock, map_tiles=MapTiles(TEMPLATE, "a"), api_key=None)
    feed = CardFeed(source, deps)
    try:
        await feed.start()
        assert len(renderer.calls) == 1
        agenda.value = ent("0", events=[])
        for listener in list(agenda.listeners):
            listener()
        await clock.advance(MIN_RENDER_INTERVAL_S + 1)
        assert len(renderer.calls) == 2  # the day changed: a new frame
    finally:
        await feed.stop()
