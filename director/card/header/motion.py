"""The header's motion: how it gets from one pose to another, as a damped spring and a pure function of time.

* **Start:** the clock springs from the centre to the margin while the island grows out of the clock's side, a 148 px
  circle at first. Its content fades in over the spring's later stretch.
* **End:** the same spring the other way: the island narrows to its circle, and is gone the moment it first reaches
  it (its content has already faded). The clock finishes settling on its own.
* **Switching activities, or a change of width (the 10:00 rollover):** the island's edges spring to the new place and
  the content cross-fades.
* **A new target mid-flight** starts from the pose the header is in right now and the speed it has, so an edge never
  stops or turns round just because the target moved the same way.
* **Two at once:** each island is a slot that moves on its own by the same rules. A compact comes and goes as a
  148 px circle tucked under the primary's right end cap (it is painted beneath the primary), so one to two is the
  primary narrowing while the compact grows out from under it, and two to one is the primary widening over it. A
  rotation or a change of primary cross-fades each slot to its new content and place; both spring alike, so the gap
  between them holds.
* **The next weather alert** (the same activity, its next turn): the text slides up inside a capsule that stays put,
  the old out over the top as the new comes up from below, both opaque, while the key line cross-fades. It runs on
  the content's fade, which never overshoots.

The spring overshoots its target a little. Geometry is not held to the target on the way (the capsule is allowed to
run past it) but stays inside the frame and the header band, and never gets narrower than its circle; content
alpha is held to 0..1 and fades on the spring's progress up to the point it first reaches its target.

`pose_at` is the whole model; `MotionTracker` is the little state a renderer keeps to turn a stream of rest poses
(what the source says the header should be) into the poses to paint.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

from director.card.header.clock import ClockPose, slot_width
from director.card.header.island import Geometry, IslandPose, Layer
from director.card.header.paint import HeaderPose
from director.card.header.tokens import FRAME, ISLAND_GAP, RESERVE
from director.card.header.type import numeric_w

# ---- the spring: tuned by eye by changing the first three -------------------------------------------------------
OVERSHOOT = 0.06  # how far past its target a move goes, as a share of its travel
SETTLE_S = 0.55  # when a move is within SETTLE_PX of its target for good ...
SETTLE_PX = 0.5
SETTLE_TRAVEL = 1088.0  # ... for a move across the whole frame (the longest there is)
_LN_OVERSHOOT = math.log(OVERSHOOT)
DAMPING = -_LN_OVERSHOOT / math.hypot(math.pi, _LN_OVERSHOOT)  # ζ: the damping ratio that gives that overshoot
_DAMPED = math.sqrt(1 - DAMPING**2)
DECAY = math.log(SETTLE_TRAVEL / (SETTLE_PX * _DAMPED)) / SETTLE_S  # ζω: the envelope's decay per second
OMEGA = DECAY / DAMPING  # the natural frequency, rad/s
OMEGA_D = OMEGA * _DAMPED  # the damped one: what the motion rings at
CROSS_S = (math.pi - math.atan(OMEGA_D / DECAY)) / OMEGA_D  # when the spring first reaches its target
FADE_IN = (0.4, 1.0)  # the fade's progress over which a new island's content fades in ...
FADE_OUT = (0.0, 0.6)  # ... and over which a going island's content fades out (the content goes first)
FADE_S = 0.45  # when content that arrives (a new island's, a cross-fade's) is fully in: the spring at a slower pace
_FADE_RATE = CROSS_S / FADE_S  # so its first arrival at 1 is then
DROP_WITHIN_PX = 1.0  # a going capsule this close to its circle's width is done
GONE_WITHIN_PX = 0.5  # text this close to a whole capsule above its place has left
CAPSULE_FADE_S = 0.08  # how long a going island's whole capsule takes to fade out ...
CAPSULE_LEAD_S = 0.06  # ... finishing this long before it is dropped (a slow paint is up to this late), so the drop is
#                        of nothing that can be seen


def spring_s(t: float) -> float:
    """The step response: 0 at t = 0 with no speed, 1 at rest, a little over 1 on the way."""
    if t <= 0:
        return 0.0
    return 1 - math.exp(-DECAY * t) * (math.cos(OMEGA_D * t) + DECAY / OMEGA_D * math.sin(OMEGA_D * t))


def spring_g(t: float) -> float:
    """The impulse response: the displacement a unit of starting speed adds, t seconds on."""
    return 0.0 if t <= 0 else math.exp(-DECAY * t) * math.sin(OMEGA_D * t) / OMEGA_D


def spring_dg(t: float) -> float:
    """g's slope: the share of the starting speed still there, t seconds on (1 at t = 0)."""
    if t <= 0:
        return 1.0
    return math.exp(-DECAY * t) * (math.cos(OMEGA_D * t) - DECAY / OMEGA_D * math.sin(OMEGA_D * t))


def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return min(hi, max(lo, v))


def _ramp(q: float, span: tuple[float, float]) -> float:
    """0 up to the span's start, linear to 1 at its end."""
    lo, hi = span
    return _clamp((q - lo) / (hi - lo))


def _lerp(a: float, b: float, e: float) -> float:
    return a + (b - a) * e


def fade_progress(elapsed_s: float) -> float:
    """How far content that arrives has faded in, 0..1: a spring's progress, run slower than the capsule's so the
    content settles in after the shape has (a fade as short as the capsule's first crossing is only four frames).
    Done when that spring first reaches 1, not the spring itself, which rings: a fade that came back would show the
    old content again."""
    return 1.0 if elapsed_s >= FADE_S else _clamp(spring_s(elapsed_s * _FADE_RATE))


def leave_progress(elapsed_s: float) -> float:
    """How far content that is going has faded out: the capsule's own spring, done when it first reaches its target,
    so the content is gone by the time a going island is down to its circle."""
    return 1.0 if elapsed_s >= CROSS_S else _clamp(spring_s(elapsed_s))


@dataclass(frozen=True)
class GeoVelocity:
    """How fast a capsule's edges move, in px per second."""

    x0: float = 0.0
    x1: float = 0.0
    top: float = 0.0
    h: float = 0.0

    def scaled(self, k: float) -> GeoVelocity:
        return GeoVelocity(self.x0 * k, self.x1 * k, self.top * k, self.h * k)


@dataclass(frozen=True)
class HeaderVelocity:
    """How fast each moving part of a header is going, in px per second: the clock's x and each slot's edges."""

    clock_x: float = 0.0
    island: GeoVelocity | None = None
    compact: GeoVelocity | None = None

    def scaled(self, k: float) -> HeaderVelocity:
        return HeaderVelocity(self.clock_x * k, *(None if g is None else g.scaled(k) for g in (self.island, self.compact)))


NO_VELOCITY = HeaderVelocity()


@dataclass(frozen=True)
class HeaderMotion:
    """A move from `start` to `target` beginning at `t0` (seconds on any steady clock). `velocity`: how fast `start`
    was moving when the move began (nothing, when it was sitting still)."""

    start: HeaderPose
    target: HeaderPose
    t0: float
    velocity: HeaderVelocity = NO_VELOCITY


def clock_left(clock: ClockPose) -> float:
    """The x the clock's text starts at, however it is anchored."""
    return clock.x if clock.anchor == "l" else clock.x - numeric_w(clock.text, clock.px, clock.weight, False) / 2


def settled(motion: HeaderMotion, now: float) -> bool:
    return now - motion.t0 >= SETTLE_S


# ---- poses -------------------------------------------------------------------------------------------------------


def _circle(bare: HeaderPose, like: Geometry) -> Geometry:
    """Where the island is when it is only a circle: at the clock's side (as the clock sits in `bare`, a pose with
    no island), or at `like`'s left edge when there is no clock to sit beside."""
    x0 = like.x0
    if bare.clock is not None:
        x0 = clock_left(bare.clock) + slot_width(bare.clock.text) + ISLAND_GAP
    return replace(like, x0=x0, x1=x0 + like.h)


def _tucked(primary: Geometry) -> Geometry:
    """Where a compact is when it is only a circle: under the primary's right end cap."""
    return replace(primary, x0=primary.x1 - primary.h)


def _ends(s: HeaderPose, t: HeaderPose) -> tuple[tuple[Geometry, Geometry], tuple[Geometry, Geometry] | None]:
    """Where the island and (if there is one) the compact start and end, at least one of `s` and `t` having an
    island. A missing end is at its seed geometry."""
    a, b = s.island, t.island
    assert a is not None or b is not None
    geo_a = a.geometry if a is not None else _circle(s, b.geometry)  # type: ignore[union-attr]
    geo_b = b.geometry if b is not None else _circle(t, a.geometry)  # type: ignore[union-attr]
    ca, cb = s.compact, t.compact
    if ca is None and cb is None:
        return (geo_a, geo_b), None
    return (geo_a, geo_b), (ca.geometry if ca is not None else _tucked(geo_a),
                            cb.geometry if cb is not None else _tucked(geo_b))


def _confined(g: Geometry, hold_left: bool) -> Geometry:
    """`g` held inside the frame and the header band, and no narrower than its circle: an overshoot is allowed to run
    past the target, not out of the picture. A capsule that is too narrow is widened on the side that moves
    (`hold_left`: the right edge, else the left one), so the edge that is staying put does."""
    h = _clamp(g.h, 0.0, RESERVE)
    top = _clamp(g.top, 0.0, RESERVE - h)
    x0, x1 = g.x0, g.x1
    if x1 - x0 < h:
        x0, x1 = (x0, x0 + h) if hold_left else (x1 - h, x1)
    x0 = _clamp(x0, 0.0, FRAME - h)
    return Geometry(x0, _clamp(x1, x0 + h, FRAME), top, h)


def _geometry(a: Geometry, b: Geometry, e: float, push: GeoVelocity | None) -> Geometry:
    """`a` to `b`, `e` of the way (past 1 on an overshoot), plus the displacement `push` that the speed it started
    with adds."""
    p = push or GeoVelocity()
    free = Geometry(_lerp(a.x0, b.x0, e) + p.x0, _lerp(a.x1, b.x1, e) + p.x1,
                    _lerp(a.top, b.top, e) + p.top, _lerp(a.h, b.h, e) + p.h)
    return _confined(free, hold_left=abs(b.x0 - a.x0) <= abs(b.x1 - a.x1))


def _clock(s: HeaderPose, t: HeaderPose, e: float, push: float) -> ClockPose | None:
    if s.clock is None or t.clock is None:
        return t.clock  # switching the clock on or off is not a motion
    return replace(t.clock, x=_lerp(clock_left(s.clock), clock_left(t.clock), e) + push, anchor="l")


def _scaled(layers: tuple[Layer, ...], keep: float, shift: float) -> tuple[Layer, ...]:
    scaled = (replace(lay, alpha=lay.alpha * keep, dx=lay.dx + shift) for lay in layers)
    return tuple(lay for lay in scaled if lay.alpha > 0)


def _risen(layers: tuple[Layer, ...], by: float, h: float) -> tuple[Layer, ...]:
    """The outgoing `layers` `by` px higher, without those that have left a capsule `h` tall over its top."""
    moved = (replace(lay, dy=lay.dy - by) for lay in layers)
    return tuple(lay for lay in moved if lay.dy > GONE_WITHIN_PX - h)


def _travel(a: IslandPose, b: IslandPose, h: float) -> float:
    """How far up the text goes on the way from `a` to `b`: a capsule's height to the activity's next turn, on top
    of what is left of a slide in progress. None from one activity to another: that is a cross-fade."""
    if a.key != b.key:
        return 0.0
    return a.dy if a.turn == b.turn else a.dy + h


def _slot(a: IslandPose | None, b: IslandPose | None, geo_a: Geometry, geo_b: Geometry, e: float, fade: Fade,
          out: float, push: GeoVelocity | None) -> IslandPose | None:
    """One island `e` of the way (on the spring) from `a` to `b`, with its content `fade` of the way. A missing end
    is at its seed geometry (`geo_a` or `geo_b`)."""
    q = fade.arrive
    if a is None and b is None:
        return None
    geo = _geometry(geo_a, geo_b, e, push)
    shift = geo.x0 - geo_a.x0  # layers that were there follow the island's left edge
    if a is None:  # in: the content fades in last
        return replace(b, geometry=geo, alpha=_ramp(q, FADE_IN), dx=0.0, below=())
    if b is None:  # out, from wherever it is: the content fades out first
        keep = 1 - _ramp(fade.leave, FADE_OUT)
        return replace(a, geometry=geo, alpha=a.alpha * keep, below=_scaled(a.below, keep, 0.0),
                       capsule=a.capsule * (1 - out))
    travel = _travel(a, b, geo.h)
    if a.key == b.key and a.turn != b.turn:  # the next turn pushes the last one out, the key lines cross-fading
        top, line = 1.0, q
        below = tuple(replace(lay, line=lay.line * (1 - q)) for lay in _scaled(a.layers, 1.0, shift))
    else:  # a different activity or a different width: cross-fade
        same = a.content == b.content and a.key == b.key
        top, line = a.alpha + (1 - a.alpha) * q if same else q, _lerp(a.line, 1.0, q)
        below = _scaled(a.below if same else a.layers, 1 - q, shift)
    return replace(b, geometry=geo, alpha=top, dx=geo.x0 - geo_b.x0, dy=travel * (1 - q), line=line,
                   below=_risen(below, travel * q, geo.h),
                   capsule=a.capsule + (1 - a.capsule) * q)  # a fading island that is wanted again comes back


def _inherited(motion: HeaderMotion) -> HeaderVelocity:
    """The speed `motion` began with, for the parts that were there to have it."""
    v, s, t = motion.velocity, motion.start, motion.target
    return HeaderVelocity(v.clock_x if s.clock is not None and t.clock is not None else 0.0,
                          v.island if s.island is not None else None, v.compact if s.compact is not None else None)


def capsule_out(elapsed_s: float, drop_s: float) -> float:
    """How far a going island's whole capsule has faded out, 0..1, when it is to be dropped at `drop_s`."""
    return _ramp(elapsed_s, (drop_s - CAPSULE_LEAD_S - CAPSULE_FADE_S, drop_s - CAPSULE_LEAD_S))


@dataclass(frozen=True)
class Fade:
    """How far content has faded: what arrives (a new island's, a cross-fade's), and what goes; and how far the
    whole capsule of a slot that goes has faded (the primary's, then the compact's: they are dropped at different
    times when only the compact goes)."""

    arrive: float
    leave: float
    island_out: float = 0.0
    compact_out: float = 0.0


def _blend(s: HeaderPose, t: HeaderPose, e: float, fade: Fade, push: HeaderVelocity = NO_VELOCITY) -> HeaderPose:
    """The pose `e` of the way (on the spring) from `s` to `t`, at least one of which has an island, with its content
    `fade` of the way; `push` is the displacement the speed it started with adds."""
    (geo_a, geo_b), compact_ends = _ends(s, t)
    island = _slot(s.island, t.island, geo_a, geo_b, e, fade, fade.island_out, push.island)
    compact = None
    if compact_ends is not None:
        compact = _slot(s.compact, t.compact, *compact_ends, e, fade, fade.compact_out, push.compact)
    return HeaderPose(_clock(s, t, e, push.clock_x), island, compact)


def pose_at(motion: HeaderMotion, now: float) -> HeaderPose:
    """The header `now` seconds into the motion; exactly `target` once it has settled."""
    elapsed = now - motion.t0
    start, target = motion.start, motion.target
    if elapsed >= SETTLE_S or (start.island is None and target.island is None):
        return target
    island_drop = CROSS_S if target.island is None else SETTLE_S
    fade = Fade(fade_progress(elapsed), leave_progress(elapsed), capsule_out(elapsed, island_drop),
                capsule_out(elapsed, CROSS_S if target.island is None else SETTLE_S))
    pose = _blend(start, target, spring_s(elapsed), fade, _inherited(motion).scaled(spring_g(elapsed)))
    if elapsed >= CROSS_S and target.island is None:
        # A slot that is going is dropped at the first moment after the capsule has reached its circle that it can no
        # longer be seen: faded out whole, or down to its circle. Whatever the clock is doing. (A compact under a
        # primary that stays is dropped when the move ends, hidden under its end cap until then, so a reversal finds
        # it where it was.)
        pose = replace(pose, island=_kept(pose.island), compact=_kept(pose.compact))
    return replace(pose, clock=_text_of(pose.clock, target.clock))


def _kept(slot: IslandPose | None) -> IslandPose | None:
    """`slot` unless it can no longer be seen: faded out whole, or down to its circle."""
    gone = slot is None or slot.capsule <= 0 or slot.geometry.w <= slot.geometry.h + DROP_WITHIN_PX
    return None if gone else slot


def _text_of(clock: ClockPose | None, newest: ClockPose | None) -> ClockPose | None:
    """The clock shows the newest time even while it moves."""
    return clock if clock is None or newest is None else replace(clock, text=newest.text)


def velocity_at(motion: HeaderMotion, now: float) -> HeaderVelocity:
    """How fast each part of the header is going `now`, in px per second: analytic, so the settle's snap to the
    target is not in it. Nothing once settled."""
    elapsed = now - motion.t0
    start, target = motion.start, motion.target
    if elapsed >= SETTLE_S or (start.island is None and target.island is None):
        return NO_VELOCITY
    rate, kept = OMEGA**2 * spring_g(elapsed), spring_dg(elapsed)  # the step's speed, per px of travel; the old speed left
    (geo_a, geo_b), compact_ends = _ends(start, target)
    inherited = _inherited(motion)

    def of(a: Geometry, b: Geometry, v0: GeoVelocity | None) -> GeoVelocity:
        v = v0 or GeoVelocity()
        return GeoVelocity(*((y - x) * rate + w * kept for x, y, w in
                             ((a.x0, b.x0, v.x0), (a.x1, b.x1, v.x1), (a.top, b.top, v.top), (a.h, b.h, v.h))))

    clock = 0.0
    if start.clock is not None and target.clock is not None:
        clock = (clock_left(target.clock) - clock_left(start.clock)) * rate + inherited.clock_x * kept
    return HeaderVelocity(clock, of(geo_a, geo_b, inherited.island),
                          None if compact_ends is None else of(*compact_ends, inherited.compact))


def follow(motion: HeaderMotion, target: HeaderPose, now: float) -> HeaderMotion:
    """A motion to `target` that starts from the pose `motion` is in at `now`, going as fast as it is."""
    return HeaderMotion(pose_at(motion, now), target, now, velocity_at(motion, now))


# ---- what a renderer keeps ---------------------------------------------------------------------------------------


def _slot_moves(a: IslandPose | None, b: IslandPose | None) -> bool:
    if a is None or b is None:
        return a is not b
    return a.key != b.key or a.geometry != b.geometry or a.turn != b.turn


def _moves(prev: HeaderPose, new: HeaderPose) -> bool:
    """Whether going from rest pose `prev` to `new` is a motion: either island comes, goes or changes activity, turn
    or place. A clock tick, or new content in the same activities, turns and places, is only a repaint."""
    return _slot_moves(prev.island, new.island) or _slot_moves(prev.compact, new.compact)


class MotionTracker:
    """Turns the rest poses a source gives, one per frame, into the poses to paint."""

    def __init__(self) -> None:
        self._rest: HeaderPose | None = None  # the last target
        self._motion: HeaderMotion | None = None

    def pose(self, target: HeaderPose, now: float) -> HeaderPose:
        motion = self._motion if self._motion is not None and not settled(self._motion, now) else None
        if self._rest is not None and _moves(self._rest, target):
            motion = follow(motion, target, now) if motion is not None else HeaderMotion(self._rest, target, now)
        elif motion is not None:
            motion = replace(motion, target=target)  # the same move, to the newest look of the same place
        self._rest, self._motion = target, motion
        return target if motion is None else pose_at(motion, now)

    def animating(self, now: float) -> bool:
        """Whether a motion is still owed a paint at rest. `now` is deliberately not consulted: a paint takes
        time, so the clock is later than the one the last frame was sampled at, and a motion that looks settled
        here may have been painted mid-way. `pose` drops the motion on the call that finds it settled, so the
        rest pose is always painted once before this goes false."""
        return self._motion is not None
