"""Scripted header scenarios played through a real CardFeed, recording what the encoder would see, frame by frame.

The feed is real (a card feed over a HeaderedRenderer with the activity header), the clock is a FakeClock, and Home
Assistant is a fake whose entities the script changes. A sampler does what the remuxer's writer does: every
1/ENCODE_FPS it takes the feed's latest frame. Each sample records the header pose that frame was painted with
(read from the painter, not from pixels) and a digest of the frame itself, so a frame that repeats is not counted as
a new one.

The invariants hold for every scenario: the clock's and each island's x move at most one spring step between
frames, neither island blinks out and back, every transition shows at least MIN_FRAMES distinct frames, an island
appears only as a faded circle and leaves only faded, the capsules stay inside the frame and never narrower than
their circle, and the two islands of a pair never overlap while it moves.

Where weather alerts take turns (`swaps`), the capsules additionally hold still from one to the next (a swap is not a
move, so `jumps` sees any edge that shifts), the text never jumps, and an alert is always to be seen.
"""

from __future__ import annotations

import asyncio
import itertools
import math
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from unittest.mock import patch
from zoneinfo import ZoneInfo

from PIL import Image

from director.activities.alert_rotation import AlertRotation
from director.activities.board import ActivityBoard
from director.activities.model import Activity
from director.activities.rotation import CompactRotation
from director.card import ENCODE_FPS
from director.card.feed import CardFeed, FeedDeps
from director.card.header_feed import HeaderFeed
from director.card.np_feed import NowPlayingFeed, NpFeedDeps
from director.card.render import RenderResult
from director.card.header import renderer as header_renderer
from director.card.header.motion import FADE_S, SETTLE_S, MotionTracker, clock_left, fade_progress, spring_s
from director.card.header.renderer import HeaderedRenderer
from director.card.header.shapes import T
from director.card.header.source import ActivityHeader
from director.card.header.tokens import FRAME, ISLAND_H, PAIR_GAP
from director.card.panel_render import OVERLAY_SIZE
from director.ha import EntityData
from director.map_tiles import MapTiles
from tests.fakes import FakeClock
from tests.test_header_alert import activity as alert_activity
from tests.test_header_rain import rain_activity, series
from tests.test_card_feed import SOURCE, FakeHa, FakeRenderer, ent
from tests.test_np_feed import PLAYING, FakeLive

TZ = ZoneInfo("America/New_York")
UTC = timezone.utc
FRAME_INTERVAL_S = 1.0 / ENCODE_FPS  # the sampler takes frames at the rate the encoder really does
ROTATE_S = 5  # the compact's rotation: shorter than the setting's default (10 s), to keep the long scenarios short
# Distinct frames in one transition. A move that only cross-fades (nothing travels) shows new frames for as long as
# its fade runs, FADE_S, and nothing else moves: floor(FADE_S * fps) is what it must show (6 at 15 fps). That is a
# guard against a feed or a curve that shows less than that, not a test of the spring: at 15 fps the old 400 ms
# ease-out shows as many (6-9 frames to the spring's 7-11), so a frame count cannot tell the two curves apart.
MIN_FRAMES = math.floor(FADE_S * ENCODE_FPS)
STEP_JITTER = 1.5  # a sample may see a painted frame up to 1.5 intervals after the last one it saw
SPAN_TOLERANCE_PX = 1.0  # rounding in the painter's coordinates; anything real is tens of pixels
IDLE_S = 2.0  # the quiet at the end of a scenario in which nothing may repaint at the burst rate
NEXT_MOVE_SLACK_S = 0.1  # how early a scripted move may really begin
BLINK_S = 1.0  # visible → hidden → visible within this long is a bug (rules/common/game-presentation.md)
GONE = 0.01  # a capsule this faint (under 3/255) is not there: dropping it is not a vanish


FRAME_PX = 272  # a quarter of the real frame: the poses are in 1088 units whatever the size, and this keeps it quick
BACKDROP = (30, 30, 40)


class BigInner(FakeRenderer):
    """FakeRenderer with a frame big enough to paint a header on."""

    def __init__(self, *args, frame_px: int = FRAME_PX, backdrop: tuple[int, int, int] = BACKDROP, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.frame_px, self.backdrop = frame_px, backdrop

    def render(self, *args, **kwargs):
        return replace(super().render(*args, **kwargs),
                       image=Image.new("RGB", (self.frame_px, self.frame_px), self.backdrop))


class NpInner:
    """A Now Playing renderer that draws a plain frame, and reports `animating` while `busy` renders remain."""

    def __init__(self, frame_px: int = FRAME_PX, backdrop: tuple[int, int, int] = BACKDROP) -> None:
        self.busy = 0
        self.frame_px, self.backdrop = frame_px, backdrop

    def render(self, state, now, *, artwork, device, icon=None):
        animating = self.busy > 0
        self.busy = max(0, self.busy - 1)
        return RenderResult(Image.new("RGB", (self.frame_px, self.frame_px), self.backdrop), None, (),
                            animating=animating)


class SmallOverlay:
    """A stream's header-only overlay (`TransparentOverlay`'s frame, RGBA and nothing on it) at the trace's frame size
    instead of the real 1088 x ~1300: the poses are in 1088 units whatever the size, and a paint and a hash of the
    real one cost sixteen times as much."""

    def __init__(self, frame_px: int = FRAME_PX) -> None:
        self._size = (frame_px, round(frame_px * OVERLAY_SIZE[1] / OVERLAY_SIZE[0]))

    def render(self, *_, **__) -> RenderResult:
        return RenderResult(Image.new("RGBA", self._size, (0, 0, 0, 0)), None, ())


@dataclass
class Rig:
    """What a script can reach besides HA: the inner renderer, to keep it animating, and a card change to make."""

    inner: object
    live: object = None
    changes: int = 0


def text_activity(id: str, entity: str, title: str) -> Activity:
    return Activity(id=id, name=title, enabled=True, entity=entity,
                    template={"type": "text", "title": title, "subtitle": "state"},
                    active_when={"type": "ha_state", "entity_id": entity, "match": {"equals": "open"},
                                 "hold_after_min": 5, "max_min": None})


GARAGE = text_activity("garage", "cover.garage", "Garage door open")
DOOR = text_activity("door", "binary_sensor.door", "Front door open")
SHED = text_activity("shed", "binary_sensor.shed", "Shed open")


@dataclass(frozen=True)
class Tick:
    t: float  # seconds since the scenario began
    digest: int  # of the frame's bytes
    clock_x: float | None  # where the clock's text starts
    x0: float | None  # the island's edges
    x1: float | None
    alpha: float | None  # the island's content alpha
    visible: bool  # an island is painted
    at_rest: bool = True  # the islands (if any) are fully in: opaque, unshifted, nothing fading out beneath them
    cx0: float | None = None  # the compact's edges
    cx1: float | None = None
    calpha: float | None = None
    cvisible: bool = False  # a compact is painted
    paired: bool = False  # painted on the way from one pair to another, when the gap between them must hold
    capsule: float | None = None  # the island's opacity as a whole (fill, key line and content)
    ccapsule: float | None = None  # the compact's
    layers: tuple[tuple[str, float, float], ...] = ()  # the island's (first word of its title, dy, alpha)


@dataclass
class Spy:
    """Remembers the pose the painter was last given."""

    pose: object = None
    target: object = None  # the rest pose the tracker was last asked to move to
    paired: bool = False  # the tracker's current move goes from a pair at rest to another pair


@dataclass
class Trace:
    ticks: list[Tick] = field(default_factory=list)  # what the encoder would have seen: one per sampled frame
    painted: list[Tick] = field(default_factory=list)  # every pose the painter was given, sampled or not
    final_frame: int = 0  # digest of the frame the feed was serving when the scenario ended
    idle_paints: int = 0  # paints made in the last IDLE_S of the scenario, long after the last move settled
    moves: tuple[float, ...] = ()  # when something that should start a transition happened
    swaps: tuple[float, ...] = ()  # when the next alert should slide in, in a capsule that holds still
    paint_cost_s: float = 0.0  # the longest a paint took: it delays the next frame by that much


@dataclass(frozen=True)
class Scenario:
    name: str
    start: datetime  # wall time at t = 0
    activities: tuple[Activity, ...]
    script: tuple[tuple[float, Callable[[FakeHa], None]], ...]  # (t, what HA does), in order
    end: float
    moves: tuple[float, ...]  # the times a transition begins, which the invariants then expect
    data: tuple[tuple[str, Callable[[datetime], EntityData]], ...] = ()  # entities HA holds, built from the start time
    swaps: tuple[float, ...] = ()  # the times one alert gives way to the next


def open_(entity: str) -> Callable[[FakeHa], None]:
    return lambda ha: ha.change(entity, ent("open"))


def busy_open(entity: str, renders: int = 6) -> Callable[[FakeHa], None]:
    """The activity starts in the same event that changes the card itself, which then animates for `renders`
    frames: the header's transition must not wait for the card's full renders."""

    def act(ha: FakeHa) -> None:
        rig = ha.rig
        rig.changes += 1
        if rig.live is not None:
            rig.inner.busy = renders
            rig.live.notify("den")
        else:
            rig.inner.animate_frames = renders
            ha.change("sensor.pin", ent(str(1000 + rig.changes)))
        ha.change(entity, ent("open"))

    return act


def close(entity: str) -> Callable[[FakeHa], None]:
    return lambda ha: ha.change(entity, ent("closed"))


def _layers(island) -> tuple[tuple[str, float, float], ...]:
    """What is in the island's capsule: an alert is named by its title's first word, which neither its place ("2/3")
    nor an ellipsis changes."""
    if island is None:
        return ()
    titles = (next((p.s for p in lay.content.prims if isinstance(p, T)), "") for lay in island.layers)
    return tuple((title.split(" ")[0], getattr(lay, "dy", 0.0), lay.alpha)
                 for title, lay in zip(titles, island.layers))


def _tick(t: float, frame: bytes, pose, target=None, paired: bool = False) -> Tick:
    """`target` is the rest pose the painter was heading for; with it, `at_rest` means the pose IS that target,
    geometry and clock position included, not merely an opaque island."""
    island, compact = pose.island, pose.compact
    resting = all(i is None or i.at_rest for i in (island, compact))
    return Tick(t, zlib.crc32(frame), None if pose.clock is None else clock_left(pose.clock),
                None if island is None else island.geometry.x0, None if island is None else island.geometry.x1,
                None if island is None else island.alpha, island is not None,
                resting if target is None else pose is target or pose == target,
                None if compact is None else compact.geometry.x0, None if compact is None else compact.geometry.x1,
                None if compact is None else compact.alpha, compact is not None, paired,
                None if island is None else island.capsule, None if compact is None else compact.capsule,
                _layers(island))


def _gapped(pose) -> bool:
    """A pair whose islands are PAIR_GAP apart: one at rest, or caught between two such."""
    return (pose.island is not None and pose.compact is not None
            and abs(pose.compact.geometry.x0 - pose.island.geometry.x1 - PAIR_GAP) <= SPAN_TOLERANCE_PX)


async def play(scenario: Scenario, feed_kind: str = "card", paint_cost: tuple[float, ...] = (), *,
               frame_px: int = FRAME_PX, backdrop: tuple[int, int, int] = BACKDROP,
               on_sample: Callable[[float, bytes], None] | None = None) -> Trace:
    """Run `scenario` through a `card`, `np` (Now Playing) or `overlay` (a plain stream's header-only) feed.

    `paint_cost` is how long each paint takes, in seconds, cycling through the values: a real paint is 6-31 ms of
    the loop's time, so the clock the feed reads after it is later than the one it painted with. `frame_px` and
    `backdrop` size and colour a card's frame (the film plays it at the real 1088), and `on_sample(t, frame)` is told
    every frame the sampler takes: what the encoder would be given."""
    clock, ha, spy = FakeClock(scenario.start), FakeHa(), Spy()
    ha.data = {**ha.data, "cover.garage": ent("closed"), "binary_sensor.door": ent("closed"),
               "binary_sensor.shed": ent("closed"), **{entity: make(scenario.start) for entity, make in scenario.data}}
    ha.order = list(scenario.activities)  # what a script reorders
    board = ha.board = ActivityBoard(lambda: tuple(ha.order), ha)
    header = ActivityHeader(TZ, board, rotation=CompactRotation(clock.monotonic, lambda: ROTATE_S),
                            alerts=AlertRotation(clock.monotonic, lambda: ROTATE_S))
    real_paint, real_pose = header_renderer.paint_header, MotionTracker.pose
    trace = Trace(moves=scenario.moves, swaps=scenario.swaps, paint_cost_s=max(paint_cost, default=0.0))
    costs = itertools.cycle(paint_cost or (0.0,))

    def spying(base, pose, position="top"):
        spy.pose = pose
        at = clock.monotonic()
        painted = real_paint(base, pose, position)
        trace.painted.append(_tick(at, painted.tobytes(), pose, spy.target, spy.paired))
        clock._mono += next(costs)  # the paint takes time: whoever looks at the clock next sees it
        return painted

    if feed_kind == "np":
        live, inner = FakeLive(), NpInner(frame_px, backdrop)
        live.states["den"] = PLAYING
        ha.rig = Rig(inner, live)
        feed = NowPlayingFeed("den", NpFeedDeps(HeaderedRenderer(inner, header, clock), live, clock))
    elif feed_kind == "overlay":
        feed = HeaderFeed(HeaderedRenderer(SmallOverlay(frame_px), header, clock), clock)
    else:
        inner = BigInner(frame_px=frame_px, backdrop=backdrop)
        ha.rig = Rig(inner)
        deps = FeedDeps(renderer=HeaderedRenderer(inner, header, clock), ha=ha, images=None, tiles=None, clock=clock,
                        map_tiles=MapTiles("https://t/{z}/{x}/{y}", "a"), api_key=None)
        feed = CardFeed(SOURCE, deps)

    async def sample() -> None:
        while True:
            frame = feed.frame_bytes()
            trace.ticks.append(_tick(clock.monotonic(), frame, spy.pose))
            if on_sample is not None:
                on_sample(clock.monotonic(), frame)
            await clock.sleep(FRAME_INTERVAL_S)

    def tracking(tracker, target, now):
        spy.target = target
        pose = real_pose(tracker, target, now)
        motion = tracker._motion
        spy.paired = _gapped(target) and (motion is None or _gapped(motion.start))
        return pose

    with patch.object(header_renderer, "paint_header", spying), patch.object(MotionTracker, "pose", tracking):
        await feed.start()
        sampler = asyncio.create_task(sample())
        try:
            for at, act in scenario.script:
                await clock.advance(at - clock.monotonic())
                act(ha)
            await clock.advance(scenario.end - IDLE_S - clock.monotonic())
            before = len(trace.painted)
            await clock.advance(IDLE_S)
            trace.idle_paints = len(trace.painted) - before
            trace.final_frame = zlib.crc32(feed.frame_bytes())
        finally:
            sampler.cancel()
            await asyncio.gather(sampler, return_exceptions=True)
            await feed.stop()
    return trace


# ---- invariants --------------------------------------------------------------------------------------------------


def _spans(moves: tuple[float, ...]) -> list[tuple[float, float]]:
    """The time ranges transitions occupy: each move's settling time plus one frame, overlapping ones merged."""
    spans: list[tuple[float, float]] = []
    for t in sorted(moves):
        lo, hi = t, t + SETTLE_S + FRAME_INTERVAL_S
        spans[-1:] = [(spans[-1][0], max(spans[-1][1], hi))] if spans and lo <= spans[-1][1] else [*spans[-1:], (lo, hi)]
    return spans


def _in(spans: list[tuple[float, float]], t: float) -> bool:
    return any(lo <= t <= hi for lo, hi in spans)


QUANTITIES = ("clock_x", "island_x0", "island_x1", "compact_x0", "compact_x1")


def _quantities(tick: Tick) -> dict[str, float | None]:
    return {"clock_x": tick.clock_x, "island_x0": tick.x0, "island_x1": tick.x1, "compact_x0": tick.cx0,
            "compact_x1": tick.cx1}


def spring_step(paint_cost_s: float = 0.0) -> float:
    """The largest share of a move one sampled frame may cover: the spring's steepest stretch over the time between
    two samples. A paint that takes time makes the frames after it later by as much, so their step is larger by the
    same time."""
    gap = STEP_JITTER * FRAME_INTERVAL_S + paint_cost_s
    return max(abs(spring_s(t / 1000 + gap) - spring_s(t / 1000)) for t in range(int(SETTLE_S * 1000)))


def _travel(ticks: list[Tick], name: str) -> float:
    values = [v for v in (_quantities(tk)[name] for tk in ticks) if v is not None]
    return max(values) - min(values) if values else 0.0


def _commanded_travel(painted: list[Tick], name: str, began: float, cut: float) -> float:
    """The travel a move that the next one (at `cut`) interrupted was asked for. It never reaches its target, so the
    range it painted is only the share of it that it got to. The first frame painted at or after the cut is the
    pose the interrupted move had reached (the retarget starts from it, before any momentum turns it round), so:
    how far it had gone, over how far the spring had got."""
    pairs = [(tk.t, v) for tk in painted if (v := _quantities(tk)[name]) is not None]
    if not pairs:
        return 0.0
    start = pairs[0][1]
    at_cut = next(((t, abs(v - start)) for t, v in pairs if t >= cut), None)
    got = spring_s(at_cut[0] - began) if at_cut is not None else 0.0
    return max(_travel(painted, name), at_cut[1] / got) if got > 0 else _travel(painted, name)


def jumps(trace: Trace) -> list[str]:
    """Frames where the clock or an island edge moved more than one spring step of its transition's travel, or
    moved at all outside a transition."""
    spans, found = _spans(trace.moves), []
    for lo, hi in spans:
        window = [tk for tk in trace.ticks if lo - FRAME_INTERVAL_S <= tk.t <= hi]
        # The travel is what the painter was asked for, not what the sampler happened to catch: at some frame
        # rates the sampler never sees the island's first pose (the circle at its start), which would shrink the
        # travel and make the first, legitimate eased step look like a jump.
        painted = [tk for tk in trace.painted if lo - FRAME_INTERVAL_S <= tk.t <= hi]
        inside = sorted(m for m in trace.moves if lo <= m <= hi)
        for name in QUANTITIES:
            travel = _commanded_travel(painted, name, lo, inside[1]) if len(inside) > 1 else _travel(painted, name)
            for a, b in zip(window, window[1:]):
                va, vb = _quantities(a)[name], _quantities(b)[name]
                if va is not None and vb is not None and abs(vb - va) > travel * spring_step(trace.paint_cost_s) + SPAN_TOLERANCE_PX:
                    found.append(f"{name} jumped {abs(vb - va):.1f} px of {travel:.1f} at t={b.t:.2f}")
    for a, b in zip(trace.ticks, trace.ticks[1:]):
        if _in(spans, a.t) or _in(spans, b.t):
            continue
        for name in QUANTITIES:
            va, vb = _quantities(a)[name], _quantities(b)[name]
            if va is not None and vb is not None and abs(vb - va) > SPAN_TOLERANCE_PX:
                found.append(f"{name} moved {abs(vb - va):.1f} px at rest, t={b.t:.2f}")
    return found


def blinks(trace: Trace) -> list[str]:
    """An island (the primary or the compact, each on its own) that was painted, went while it could be seen, and
    came back within BLINK_S. One that faded out first and was dropped (a close) is not a blink: its return is a
    fresh appear, and `vanishes` is what holds the drop itself to account."""
    found = []
    slots = (("island", lambda tk: tk.visible, lambda tk: tk.capsule),
             ("compact", lambda tk: tk.cvisible, lambda tk: tk.ccapsule))
    for name, visible, capsule in slots:
        gone_at, seen, last = None, False, None
        for tk in trace.ticks:
            if visible(tk) and gone_at is not None and tk.t - gone_at < BLINK_S and (capsule(last) or 0.0) > GONE:
                found.append(f"the {name} blinked out at t={gone_at:.2f} and back at t={tk.t:.2f}")
            if visible(tk):
                seen, gone_at, last = True, None, tk
            elif seen and gone_at is None:
                gone_at = tk.t
    return found


def pops(trace: Trace) -> list[str]:
    """An island (either one) that appears at more than a circle's width or with its content showing, a compact that
    appears anywhere but tucked under the primary's right end cap. (Going is `vanishes`'s.) The first frame is where
    the scenario starts, not an appearance."""
    found = []
    slots = (("island", lambda tk: (tk.visible, tk.x0, tk.x1, tk.alpha)),
             ("compact", lambda tk: (tk.cvisible, tk.cx0, tk.cx1, tk.calpha)))
    for name, of in slots:
        for i, (a, b) in enumerate(zip(trace.painted, trace.painted[1:])):
            (was, _, _, _), (now, x0, x1, alpha) = of(a), of(b)
            if now and not was and (x1 - x0 > ISLAND_H + SPAN_TOLERANCE_PX or alpha > 0):
                found.append(f"the {name} appeared {x1 - x0:.0f} px wide at alpha {alpha:.2f}, t={b.t:.3f}")
            if now and not was and name == "compact" and (b.x1 is None or abs(x1 - b.x1) > SPAN_TOLERANCE_PX):
                found.append(f"the compact appeared ending at {x1:.0f}, not tucked under the primary's end "
                             f"({b.x1}), t={b.t:.3f}")
    return found


def vanishes(trace: Trace) -> list[str]:
    """A slot (the primary or the compact) removed from the painted frame while its capsule could still be seen:
    nothing that is visible may simply disappear. It fades out whole first (fill, key line and content), however
    wide it is by then."""
    found = []
    for name, capsule in (("island", lambda tk: (tk.visible, tk.capsule)), ("compact", lambda tk: (tk.cvisible, tk.ccapsule))):
        for a, b in zip(trace.painted, trace.painted[1:]):
            (was, faint), (now, _) = capsule(a), capsule(b)
            if was and not now and (faint if faint is not None else 1.0) > GONE:
                found.append(f"the {name} vanished at t={b.t:.3f} while at capsule alpha {faint:.2f}")
    return found


def overlaps(trace: Trace) -> list[str]:
    """Frames of a move from one pair to another (a rotation, a primary change with three active, a reorder) in
    which the compact starts left of where the primary ends. The gap may flex with the overshoot; it never closes.
    (The exact PAIR_GAP at rest is `settles`'s.)"""
    return [f"the islands overlap by {tk.x1 - tk.cx0:.1f} px at t={tk.t:.3f}" for tk in trace.painted
            if tk.paired and tk.visible and tk.cvisible and tk.cx0 - tk.x1 < -SPAN_TOLERANCE_PX]


def bounds(trace: Trace) -> list[str]:
    """Painted capsules that leave the frame, or are narrower than their own circle (the overshoot is not clamped to
    the target, but it is to these)."""
    found = []
    for tk in trace.painted:
        for name, x0, x1 in (("island", tk.x0, tk.x1), ("compact", tk.cx0, tk.cx1)):
            if x0 is None or x1 is None:
                continue
            if x0 < -SPAN_TOLERANCE_PX or x1 > FRAME + SPAN_TOLERANCE_PX:
                found.append(f"the {name} spans {x0:.1f}..{x1:.1f}, outside the frame, at t={tk.t:.3f}")
            if x1 - x0 < ISLAND_H - SPAN_TOLERANCE_PX:
                found.append(f"the {name} is {x1 - x0:.1f} px wide, under its circle, at t={tk.t:.3f}")
    return found


def thin_transitions(trace: Trace) -> list[str]:
    """Transitions that showed fewer than MIN_FRAMES distinct frames."""
    found = []
    for lo, hi in _spans(trace.moves + trace.swaps):
        digests = [tk.digest for tk in trace.ticks if lo <= tk.t <= hi]
        shown = 1 + sum(1 for a, b in zip(digests, digests[1:]) if a != b)
        if shown < MIN_FRAMES:
            found.append(f"only {shown} distinct frames in the transition at t={lo:.2f}")
    return found


def settles(trace: Trace) -> list[str]:
    """After every transition the last painted pose is the target pose itself (island geometry, alpha, layers
    beneath, clock position), and the frame the feed is serving is that paint: a transition that stops mid-way leaves its ghost on screen until the
    next repaint, which can be a minute away."""
    found, spans = [], _spans(trace.moves + trace.swaps)
    for i, (lo, _) in enumerate(spans):
        # The next move may begin a little before its scheduled time (the minute turns when the wall clock says),
        # and its first paint, at the start pose, is not this move's last.
        until = spans[i + 1][0] - NEXT_MOVE_SLACK_S if i + 1 < len(spans) else float("inf")
        last = next((tk for tk in reversed(trace.painted) if lo <= tk.t < until), None)
        if last is None:
            found.append(f"nothing was painted after the move at t={lo:.2f}")
        elif not last.at_rest:
            found.append(f"the last paint after the move at t={lo:.2f} (t={last.t:.3f}) is not the target pose "
                         f"(island {last.x0}..{last.x1}, alpha {last.alpha}, compact {last.cx0}..{last.cx1}, "
                         f"alpha {last.calpha}, clock {last.clock_x})")
    if trace.painted and trace.final_frame != trace.painted[-1].digest:
        found.append("the frame served at the end is not the last one painted")
    return found


def idle(trace: Trace) -> list[str]:
    """At rest nothing repaints at the burst rate: the quiet at the end of a scenario sees no more than a tick."""
    return [f"{trace.idle_paints} paints in the last {IDLE_S:.0f} s at rest"] if trace.idle_paints > 2 else []


def _fade_step(paint_cost_s: float) -> float:
    """The largest share of a slide one painted frame may cover (`spring_step`, for the slower fade it runs on)."""
    gap = STEP_JITTER * FRAME_INTERVAL_S + paint_cost_s
    return max(fade_progress(t / 1000 + gap) - fade_progress(t / 1000) for t in range(int(FADE_S * 1000)))


def slides(trace: Trace) -> list[str]:
    """Where alerts take turns, text that jumps: a layer that moves more than one step between paints, appears
    anywhere but below the capsule, or goes before it has left over the top (unless too faint to see)."""
    if not trace.swaps:
        return []
    share, found = _fade_step(trace.paint_cost_s), []
    for a, b in zip(trace.painted, trace.painted[1:]):
        was, now = ({word: (dy, alpha) for word, dy, alpha in tk.layers} for tk in (a, b))
        step = share * max([ISLAND_H, *(dy for dy, _ in (*was.values(), *now.values()))]) + SPAN_TOLERANCE_PX
        for word in was.keys() | now.keys():
            (dy0, alpha0), (dy1, alpha1) = was.get(word, (None, 0.0)), now.get(word, (None, 0.0))
            if dy0 is None:
                bad = alpha1 > share and dy1 < ISLAND_H - step
            elif dy1 is None:
                bad = alpha0 > share and dy0 + ISLAND_H > step
            else:
                bad = abs(dy1 - dy0) > step
            if bad:
                found.append(f"{word!r} jumped from dy {dy0} to {dy1} at t={b.t:.3f}")
    return found


def unseen(trace: Trace) -> list[str]:
    """Paints, from the first swap on, with no alert to be seen: none near its place and opaque enough, even counting
    both halves of a cross-fade."""
    if not trace.swaps:
        return []
    near = ISLAND_H / 2 + SPAN_TOLERANCE_PX
    return [f"no alert to be seen at t={tk.t:.3f}: {tk.layers}" for tk in trace.painted
            if tk.t >= min(trace.swaps) and sum(alpha for _, dy, alpha in tk.layers if abs(dy) <= near) < 0.45]


def problems(trace: Trace) -> dict[str, list[str]]:
    """Every invariant at once; all empty lists is a pass."""
    return {"jumps": jumps(trace), "blinks": blinks(trace), "thin": thin_transitions(trace),
            "settles": settles(trace), "idle": idle(trace), "overlaps": overlaps(trace), "bounds": bounds(trace),
            "pops": pops(trace), "vanishes": vanishes(trace), "slides": slides(trace), "unseen": unseen(trace)}


# ---- the scripted cases ------------------------------------------------------------------------------------------

EVENING = datetime(2026, 12, 9, 2, 14, 5, tzinfo=UTC)  # 9:14:05 pm in New York
BEFORE_TEN = datetime(2026, 12, 9, 2, 59, 52, tzinfo=UTC)  # 9:59:52 pm: the minute turns 8 s in
LONG = 6.0  # seconds of stillness before and after a transition


def off_on_off() -> Scenario:
    return Scenario("off→on→off", EVENING, (GARAGE,), ((2.0, open_("cover.garage")), (5.0, close("cover.garage"))),
                    end=8.0, moves=(2.0, 5.0))


def rollover() -> Scenario:
    return Scenario("9:59→10:00 with the island shown", BEFORE_TEN, (GARAGE,), ((1.0, open_("cover.garage")),),
                    end=12.0, moves=(1.0, 8.05))


def swap() -> Scenario:
    return Scenario("text→text swap", EVENING, (DOOR, GARAGE),
                    ((1.0, open_("cover.garage")), (4.0, open_("binary_sensor.door")),
                     (7.0, close("binary_sensor.door"))),
                    end=10.0, moves=(1.0, 4.0, 7.0))


def retarget() -> Scenario:
    return Scenario("closed again mid-entry", EVENING, (GARAGE,),
                    ((2.0, open_("cover.garage")), (2.2, close("cover.garage"))), end=6.0, moves=(2.0, 2.2))


def reopen() -> Scenario:
    """Closed, then opened again 0.3 s later: while the first island is still on its way out."""
    return Scenario("closed then reopened 0.3 s later", EVENING, (GARAGE,),
                    ((2.0, open_("cover.garage")), (3.0, close("cover.garage")), (3.3, open_("cover.garage"))),
                    end=7.0, moves=(2.0, 3.0, 3.3))


def quick_close() -> Scenario:
    """Closed 50 ms after it opened: the island is a part-grown capsule, carrying its speed, when it starts to go."""
    return Scenario("closed 50 ms after opening", EVENING, (GARAGE,),
                    ((2.0, open_("cover.garage")), (2.05, close("cover.garage"))), end=6.0, moves=(2.0, 2.05))


def animating_card() -> Scenario:
    """The card's own content animates (full renders pending) while the island comes and goes."""
    return Scenario("off→on→off while the card animates", EVENING, (GARAGE,),
                    ((2.0, busy_open("cover.garage")), (5.0, close("cover.garage"))), end=8.0, moves=(2.0, 5.0))


def width_change() -> Scenario:
    """The island is already up when the clock gets wider (9:59→10:00): same activity, new geometry, no fade."""
    return Scenario("island resizes at 10:00", BEFORE_TEN, (GARAGE,), (), end=12.0, moves=(8.05,),
                    data=(("cover.garage", lambda now: ent("open")),))


def _rain(now: datetime) -> EntityData:
    start = now.replace(second=0, microsecond=0)
    return EntityData("ok", MappingProxyType({"forecast": series(start, [0.2] * 60)}), None)


def _alert(now: datetime) -> EntityData:
    at = lambda hours: (now + timedelta(hours=hours)).isoformat()
    alert = {"id": "w", "event": "Wind Advisory", "severity": "Moderate", "headline": None,
             "onset": at(4), "ends": at(14), "sent": None}
    return EntityData("1", MappingProxyType({"alerts": [alert]}))


def reorder() -> Scenario:
    """Rain is on show; the list is reordered so the weather alert is: one island's content crosses into another's."""

    def alert_first(ha: FakeHa) -> None:
        ha.order.reverse()
        ha.board.edited()

    return Scenario("rain→alert by reordering", EVENING, (rain_activity(), alert_activity()), ((2.0, alert_first),),
                    end=8.0, moves=(2.0,), data=(("sensor.rain", _rain), ("nws.alerts", _alert)))


def _open(now: datetime) -> EntityData:
    return ent("open")


def one_to_two() -> Scenario:
    """The garage is on show; the door opens too: the island narrows and the compact grows in beside it."""
    return Scenario("one→two", EVENING, (GARAGE, DOOR), ((2.0, open_("binary_sensor.door")),), end=6.0,
                    moves=(2.0,), data=(("cover.garage", _open),))


def two_to_one() -> Scenario:
    """Both are on show; the door closes: the compact shrinks into the primary and the island widens."""
    return Scenario("two→one", EVENING, (GARAGE, DOOR), ((2.0, close("binary_sensor.door")),), end=6.0,
                    moves=(2.0,), data=(("cover.garage", _open), ("binary_sensor.door", _open)))


def primary_change() -> Scenario:
    """Three are active; the primary closes: the compact's activity becomes the primary and the third moves into
    the compact. Neither slot ever empties."""
    return Scenario("primary change with three active", EVENING, (GARAGE, DOOR, SHED),
                    ((2.0, close("cover.garage")),), end=6.0, moves=(2.0,),
                    data=(("cover.garage", _open), ("binary_sensor.door", _open), ("binary_sensor.shed", _open)))


def pair_reorder() -> Scenario:
    """Two text activities in a pair; the list is reordered, so they trade slots."""

    def swap_order(ha: FakeHa) -> None:
        ha.order.reverse()
        ha.board.edited()

    return Scenario("pair reorder", EVENING, (GARAGE, DOOR), ((2.0, swap_order),), end=6.0, moves=(2.0,),
                    data=(("cover.garage", _open), ("binary_sensor.door", _open)))


def rotation3() -> Scenario:
    """Three open at once: a pair appears, and with nothing else happening the compact rotates every 10 s."""

    def open_all(ha: FakeHa) -> None:
        for entity in ("cover.garage", "binary_sensor.door", "binary_sensor.shed"):
            ha.change(entity, ent("open"))

    return Scenario("rotation across three", EVENING, (GARAGE, DOOR, SHED), ((1.0, open_all),), end=14.0,
                    moves=(1.0, 1.0 + ROTATE_S, 1.0 + 2 * ROTATE_S))


ALMOST_TEN = datetime(2026, 12, 9, 2, 59, 57, tzinfo=UTC)  # 9:59:57 pm: the minute turns 3 s in


def reel() -> Scenario:
    """The approval film's sequence, a beat a second: an island appears, swaps for another activity, resizes at 10:00,
    a compact appears beside it, the compact is closed and reopened 200 ms later (a retarget with the spring in
    flight), and everything goes."""

    def swap_to_shed(ha: FakeHa) -> None:
        ha.data = {**ha.data, "binary_sensor.door": ent("closed")}  # one change for the header to see, not two
        ha.change("binary_sensor.shed", ent("open"))

    def all_closed(ha: FakeHa) -> None:
        ha.data = {**ha.data, "binary_sensor.shed": ent("closed")}
        ha.change("binary_sensor.door", ent("closed"))

    return Scenario("reel", ALMOST_TEN, (GARAGE, SHED, DOOR),
                    ((1.0, open_("binary_sensor.door")), (2.0, swap_to_shed), (4.0, open_("binary_sensor.door")),
                     (5.0, close("binary_sensor.door")), (5.2, open_("binary_sensor.door")), (7.0, all_closed)),
                    end=10.0, moves=(1.0, 2.0, 3.05, 4.0, 5.0, 5.2, 7.0))


# ---- weather alerts taking turns ---------------------------------------------------------------------------------


def _wire(event: str, severity: str, onset: datetime, ends: datetime) -> dict:
    return {"id": event, "event": event, "severity": severity, "headline": None, "onset": onset.isoformat(),
            "ends": ends.isoformat(), "sent": None}


def _alerts_data(*alerts: dict) -> EntityData:
    return EntityData(str(len(alerts)), MappingProxyType({"alerts": list(alerts)}))


def _three(now: datetime) -> tuple[dict, ...]:
    """One Severe and two Moderate, of different title lengths, in the order they are shown."""
    hour = timedelta(hours=1)
    return (_wire("Severe Thunderstorm Warning", "Severe", now - hour, now + 4 * hour),
            _wire("Wind Advisory", "Moderate", now - hour, now + 8 * hour),
            _wire("Dense Fog Advisory", "Moderate", now - 2 * hour, now + 6 * hour))


def _issue(*alerts: dict) -> Callable[[FakeHa], None]:
    return lambda ha: ha.change("nws.alerts", _alerts_data(*alerts))


def _no_alerts(_: datetime) -> EntityData:
    return _alerts_data()


def alerts_lone() -> Scenario:
    """Three alerts arrive and take turns in the lone island, all the way round."""
    return Scenario("three alerts, lone", EVENING, (alert_activity(),), ((1.0, _issue(*_three(EVENING))),),
                    end=20.0, moves=(1.0,), data=(("nws.alerts", _no_alerts),),
                    swaps=(1.0 + ROTATE_S, 1.0 + 2 * ROTATE_S, 1.0 + 3 * ROTATE_S))


def alerts_paired() -> Scenario:
    """The same beside the garage's pill: the pair forms once and then holds still."""
    return Scenario("three alerts, paired", EVENING, (alert_activity(), GARAGE), ((1.0, _issue(*_three(EVENING))),),
                    end=20.0, moves=(1.0,), data=(("nws.alerts", _no_alerts), ("cover.garage", _open)),
                    swaps=(1.0 + ROTATE_S, 1.0 + 2 * ROTATE_S, 1.0 + 3 * ROTATE_S))


def alerts_interrupted() -> Scenario:
    """A slide with things happening in it: the garage opens mid-slide (a pair forms), a more severe alert arrives
    mid-slide, and then ends, with nothing else happening, while it is on show."""
    first = 1.0 + ROTATE_S
    second = first + ROTATE_S
    tornado = _wire("Tornado Warning", "Extreme", EVENING, EVENING + timedelta(seconds=second + 3.0))
    return Scenario("alerts, interrupted", EVENING, (alert_activity(), GARAGE),
                    ((1.0, _issue(*_three(EVENING))), (first + 0.15, open_("cover.garage")),
                     (second + 0.15, _issue(*_three(EVENING), tornado))),
                    end=second + 3.0 + ROTATE_S + 4.0, moves=(1.0, first + 0.15),
                    data=(("nws.alerts", _no_alerts),),
                    swaps=(first, second, second + 0.15, second + 3.0, second + 3.0 + ROTATE_S))


ALERT_SCENARIOS = (alerts_lone, alerts_paired, alerts_interrupted)

SCENARIOS = (off_on_off, rollover, swap, retarget, reopen, quick_close, animating_card, reorder, width_change, reel)
PAIR_SCENARIOS = (one_to_two, two_to_one, primary_change, pair_reorder, rotation3)
