"""A scripted delivery, played through a real CardFeed on an injected clock, recording a per-frame trace.

The courier heads to the restaurant (Preparing), collects the order (Picking up), leaves (On the way), then drives
straight to the door: GPS fixes QUIET_GPS_S apart for the first leg (production's cadence, so
the camera settles and goes quiet between fixes), then every GPS_EVERY_S through Nearby to At
the door, and the status turns `dropoff_arrived`. Every render is recorded: time, phase, fade progress,
camera zoom, where the courier should be (its lat/lon through the frame's camera) and where
its gold core was actually painted (measured in the frame). Positions are synthetic.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import lru_cache

from director.card.camera import project
from director.card.delivery_layout import FRAME
from director.card.camera import Camera, target_camera
from director.card.delivery_render import fade_scrim, fade_t, map_points, read_inputs
from director.card.feed import CardFeed, FeedDeps
from director.card.format import wall_clock
from director.card.render import CardRenderer
from director.rules import CardSource
from tests.card_scenes import D_ETA, D_HOME, MAPBOX, DELIVERY_APP, TZ, delivery_entities, fake_tile
from tests.fakes import FakeClock

SIZE = 544  # half the real frame keeps the trace fast: 1 px here is 2 px at 1088 (the 1088 check is in
# tests/test_card_delivery_render.py); the core is 15 px across
GPS_EVERY_S = 5.0
QUIET_GPS_S = 30.0  # HA's delivery tracker updates about this often
QUIET_LEG_END_M = 2400.0
SPEED_M_S = 30.0  # brisk, so the scripted approach stays short
START_M = 3600.0
BEARING = math.radians(20)  # the courier approaches from the north-north-east
M_PER_DEG = 111_195.0
GOLD = (255, 181, 71)
BG_RGB = (11, 11, 13)
COLOUR_TOL = 3  # the scrim composite and the crossfade blend each round once
MAP_BOTTOM = 560  # frame px (1088 units) above the status line: where a marker can be measured
CORE_R = 14  # search window, px at SIZE
SETTLE_STEP_S = 0.5
SETTLE_LIMIT_S = 60.0  # fake seconds after the door; the card settles in a few


def at_distance(metres: float) -> tuple[float, float]:
    lat = D_HOME[0] + metres * math.cos(BEARING) / M_PER_DEG
    lon = D_HOME[1] + metres * math.sin(BEARING) / (M_PER_DEG * math.cos(math.radians(D_HOME[0])))
    return lat, lon


@dataclass
class Frame:
    t: float  # monotonic seconds
    now: datetime
    phase: str
    fade_old: str | None
    fade: float  # 0..1, 1 when nothing fades
    zoom: float | None
    camera: Camera | None
    target: Camera | None  # where the camera is heading: the fit of this frame's inputs, from scratch
    expected: tuple[float, float] | None  # the courier's projection, px at SIZE
    painted: tuple[float, float] | None  # the measured gold core centroid, px at SIZE
    animating: bool
    clock: str


class ScriptedHa:
    def __init__(self, entities: dict) -> None:
        self.connected = True
        self.home = D_HOME
        self.data = dict(entities)
        self._listeners: list = []

    def entity(self, entity_id):
        return self.data.get(entity_id) if self.connected else None

    def add_listener(self, listener):
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def set(self, entities: dict) -> None:
        self.data = {**self.data, **entities}
        for listener in list(self._listeners):
            listener()


@lru_cache(maxsize=None)
def cached_tile(z: int, x: int, y: int):
    return fake_tile(z, x, y)  # 256 px: the trace checks motion, not tile resampling cost


class TracingRenderer:
    def __init__(self, clock: FakeClock, ha: ScriptedHa) -> None:
        self.inner = CardRenderer(SIZE, TZ)
        self.clock, self.ha = clock, ha
        self.frames: list[Frame] = []
        self.failure: BaseException | None = None

    def render(self, card, ha, now, **kw):
        try:
            result = self.inner.render(card, ha, now, **kw)
        except BaseException as exc:
            # What gets past the feed's `except Exception` (pytest-timeout's Failed is a BaseException)
            # ends its loop task silently: keep it so run_trace raises it instead of waiting on a dead feed.
            self.failure = exc
            raise
        m = result.motion
        courier = _courier(self.ha)
        points = map_points(m.phase, read_inputs(card, ha))
        target = target_camera(m.phase, points) if points else None
        expected = painted = None
        if m.camera is not None and courier is not None:
            x, y = project(m.camera, courier)
            if 0 <= x < FRAME and 0 <= y < MAP_BOTTOM:
                k = SIZE / FRAME
                expected = (x * k, y * k)
                painted = _core_centroid(result.image, expected, m, now)
        self.frames.append(Frame(self.clock.monotonic(), now, m.phase, m.fade.old if m.fade else None,
                                 fade_t(m.fade, now), m.camera.zoom if m.camera else None, m.camera, target,
                                 expected, painted,
                                 result.animating, wall_clock(now, TZ)))
        return result


def _courier(ha: ScriptedHa):
    e = ha.entity("device_tracker.delivery_courier")
    return (e.attributes["latitude"], e.attributes["longitude"]) if e and "latitude" in e.attributes else None


def _core_centroid(image, expected, motion, now):
    """The centroid of pixels that are the courier's gold core as it shows under this frame's scrim."""
    mask = fade_scrim(SIZE, motion.fade.old if motion.fade else None, motion.phase, fade_t(motion.fade, now))
    cx, cy = expected
    xs, ys = [], []
    for y in range(max(0, int(cy) - CORE_R), min(SIZE, int(cy) + CORE_R)):
        m = mask.getpixel((0, y)) / 255
        want = tuple(c * (1 - m) + b * m for c, b in zip(GOLD, BG_RGB))
        for x in range(max(0, int(cx) - CORE_R), min(SIZE, int(cx) + CORE_R)):
            if all(abs(a - b) <= COLOUR_TOL for a, b in zip(image.getpixel((x, y)), want)):
                xs.append(x + 0.5)
                ys.append(y + 0.5)
    return (sum(xs) / len(xs), sum(ys) / len(ys)) if xs else None


@dataclass
class Trace:
    frames: list[Frame]
    settled_at: float  # monotonic time of the last animating frame's successor
    quiet_until: float  # the next scheduled (refresh or minute) render after settling
    renders_while_quiet: int
    renders_at_tick: int
    tick_clock: str
    clock_before_tick: str
    phase_changes: list[tuple[float, str]] = field(default_factory=list)


async def run_trace(start: datetime) -> Trace:
    clock = FakeClock(start)
    ha = ScriptedHa(delivery_entities("heading_to_store", at_distance(START_M), eta=D_ETA))
    renderer = TracingRenderer(clock, ha)
    deps = FeedDeps(renderer=renderer, ha=ha, images=None, tiles=WarmTiles(), clock=clock, map_tiles=MAPBOX,
                    api_key=None)
    feed = CardFeed(CardSource(id="delivery", name="Delivery", kind="card", card=DELIVERY_APP), deps)
    await feed.start()

    async def step(seconds: float) -> None:
        await clock.advance(seconds)
        if renderer.failure is not None:
            raise renderer.failure

    try:
        await step(5)
        ha.set({"sensor.delivery_order_status": delivery_entities("picking_up_order", None)[
            "sensor.delivery_order_status"]})
        await step(5)
        ha.set({"sensor.delivery_order_status": delivery_entities("out_for_delivery", None)[
            "sensor.delivery_order_status"]})
        await step(GPS_EVERY_S)
        metres = START_M
        while metres > 0:
            every = QUIET_GPS_S if metres > QUIET_LEG_END_M else GPS_EVERY_S
            metres = max(0.0, metres - SPEED_M_S * GPS_EVERY_S)
            lat, lon = at_distance(metres)
            ha.set({"device_tracker.delivery_courier": _tracker(lat, lon)})
            await step(every)
        ha.set({"sensor.delivery_order_status": delivery_entities("dropoff_arrived", None)[
            "sensor.delivery_order_status"]})
        await _until_settled(renderer, step)
        settled_at, last = clock.monotonic(), renderer.frames[-1]
        to_minute = 60 - last.now.second - last.now.microsecond / 1e6
        quiet_until = last.t + min(30.0, to_minute)
        count = len(renderer.frames)
        await step(quiet_until - clock.monotonic() - 0.01)
        quiet = len(renderer.frames) - count
        await step(0.2)
        tick = len(renderer.frames) - count - quiet
        return Trace(renderer.frames, settled_at, quiet_until, quiet, tick, renderer.frames[-1].clock, last.clock)
    finally:
        await feed.stop()


async def _until_settled(renderer: TracingRenderer, step) -> None:
    """Step until a frame stops animating. An animating frame always schedules the next one, so a step
    without a render means the feed's loop has died: fail on it rather than step forever."""
    for _ in range(int(SETTLE_LIMIT_S / SETTLE_STEP_S)):
        if not renderer.frames[-1].animating:
            return
        count = len(renderer.frames)
        await step(SETTLE_STEP_S)
        assert len(renderer.frames) > count, "an animating frame got no successor: the feed stopped rendering"
    raise AssertionError(f"still animating {SETTLE_LIMIT_S:.0f} s after the door")


def _tracker(lat: float, lon: float):
    from tests.card_scenes import ent

    return ent("not_home", latitude=lat, longitude=lon)


class WarmTiles:
    """Every tile already in memory (a warm TileCache): the trace exercises the map, not fetching."""

    def cached(self, template, z, x, y, key):
        return cached_tile(z, x, y)

    async def get(self, template, z, x, y, key):
        return cached_tile(z, x, y)
