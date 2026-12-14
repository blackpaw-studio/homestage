"""The header's motion: how it gets from one pose to another over 400 ms, as a pure function of time.

* **Start:** the clock eases from the centre to the margin while the island grows out of the clock's side, a 148 px
  circle at first. Its content fades in over the last 60 % of the time.
* **End:** the same motion played backwards (when the island was sitting still).
* **Switching activities, or a change of width (the 10:00 rollover):** the island's edges ease to the new place and
  the content cross-fades.
* **A new target mid-flight** starts from the pose the header is in right now, so nothing ever jumps.
* **Two at once:** each island is a slot that moves on its own by the same rules. A compact comes and goes as a
  148 px circle tucked under the primary's right end cap (it is painted beneath the primary), so one to two is the
  primary narrowing while the compact grows out from under it, and two to one is that played backwards. A rotation
  or a change of primary cross-fades each slot to its new content and place; both ease alike, so the gap between
  them holds.

`pose_at` is the whole model; `MotionTracker` is the little state a renderer keeps to turn a stream of rest poses
(what the source says the header should be) into the poses to paint.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from director.card.header.clock import ClockPose, slot_width
from director.card.header.island import Geometry, IslandPose, Layer
from director.card.header.paint import HeaderPose
from director.card.header.tokens import ISLAND_GAP
from director.card.header.type import numeric_w

DURATION_S = 0.4
FADE_SPAN = 0.6  # the content's share of the time: the last 60 % on the way in, the first 60 % on the way out


def ease_out(p: float) -> float:
    """Quadratic ease-out: the largest step is the first. (Cubic's first step at 10 fps covers 58 % of the travel,
    quadratic's 44 %: at the encoder's frame rate a gentler curve reads as motion rather than as a jump.)"""
    return 1 - (1 - p) ** 2


def _clamp(v: float) -> float:
    return min(1.0, max(0.0, v))


def _ramp_in(p: float) -> float:
    """Content alpha on the way in: nothing for the first 40 % of the time, then linear to 1."""
    return _clamp((p - (1 - FADE_SPAN)) / FADE_SPAN)


def _lerp(a: float, b: float, e: float) -> float:
    return a + (b - a) * e


@dataclass(frozen=True)
class HeaderMotion:
    """A move from `start` to `target` beginning at `t0` (seconds on any steady clock). `from_rest`: `start` is a
    pose the header was sitting in, not one caught mid-motion, so an exit can run the entry backwards."""

    start: HeaderPose
    target: HeaderPose
    t0: float
    from_rest: bool = True


def clock_left(clock: ClockPose) -> float:
    """The x the clock's text starts at, however it is anchored."""
    return clock.x if clock.anchor == "l" else clock.x - numeric_w(clock.text, clock.px, clock.weight, False) / 2


def progress(motion: HeaderMotion, now: float) -> float:
    return _clamp((now - motion.t0) / DURATION_S)


def settled(motion: HeaderMotion, now: float) -> bool:
    return now - motion.t0 >= DURATION_S


# ---- poses -------------------------------------------------------------------------------------------------------


def _circle(bare: HeaderPose, like: Geometry) -> Geometry:
    """Where the island is when it is only a circle: at the clock's side (as the clock sits in `bare`, a pose with
    no island), or at `like`'s left edge when there is no clock to sit beside."""
    x0 = like.x0
    if bare.clock is not None:
        x0 = clock_left(bare.clock) + slot_width(bare.clock.text) + ISLAND_GAP
    return replace(like, x0=x0, x1=x0 + like.h)


def _clock(s: HeaderPose, t: HeaderPose, e: float) -> ClockPose | None:
    if s.clock is None or t.clock is None:
        return t.clock  # switching the clock on or off is not a motion
    return replace(t.clock, x=_lerp(clock_left(s.clock), clock_left(t.clock), e), anchor="l")


def _geometry(a: Geometry, b: Geometry, e: float) -> Geometry:
    return Geometry(_lerp(a.x0, b.x0, e), _lerp(a.x1, b.x1, e), _lerp(a.top, b.top, e), _lerp(a.h, b.h, e))


def _scaled(layers: tuple[Layer, ...], keep: float, shift: float) -> tuple[Layer, ...]:
    scaled = (replace(lay, alpha=lay.alpha * keep, dx=lay.dx + shift) for lay in layers)
    return tuple(lay for lay in scaled if lay.alpha > 0)


def _tucked(primary: Geometry) -> Geometry:
    """Where a compact is when it is only a circle: under the primary's right end cap."""
    return replace(primary, x0=primary.x1 - primary.h)


def _slot(a: IslandPose | None, b: IslandPose | None, geo_a: Geometry, geo_b: Geometry, e: float,
          p: float) -> IslandPose | None:
    """One island `e` of the way (eased) and `p` of the way (in time) from `a` to `b`. A missing end is at its
    seed geometry (`geo_a` or `geo_b`)."""
    if a is None and b is None:
        return None
    geo = _geometry(geo_a, geo_b, e)
    shift = geo.x0 - geo_a.x0  # layers that were there follow the island's left edge
    if a is None:  # in: the content fades in last
        return replace(b, geometry=geo, alpha=_ramp_in(p), dx=0.0, below=())
    if b is None:  # out, from wherever it is: the content fades out first
        keep = 1 - _clamp(p / FADE_SPAN)
        return replace(a, geometry=geo, alpha=a.alpha * keep, below=_scaled(a.below, keep, 0.0))
    # a different activity or a different width: cross-fade
    same = a.content == b.content and a.key == b.key
    top = a.alpha + (1 - a.alpha) * p if same else p
    below = _scaled(a.below if same else a.layers, 1 - p, shift)
    return replace(b, geometry=geo, alpha=top, dx=geo.x0 - geo_b.x0, below=below)


def _blend(s: HeaderPose, t: HeaderPose, e: float, p: float) -> HeaderPose:
    """The pose `e` of the way (eased) and `p` of the way (in time) from `s` to `t`, at least one of which has an
    island."""
    a, b = s.island, t.island
    assert a is not None or b is not None
    geo_a = a.geometry if a is not None else _circle(s, b.geometry)  # type: ignore[union-attr]
    geo_b = b.geometry if b is not None else _circle(t, a.geometry)  # type: ignore[union-attr]
    island = _slot(a, b, geo_a, geo_b, e, p)
    ca, cb = s.compact, t.compact
    compact = _slot(ca, cb, ca.geometry if ca is not None else _tucked(geo_a),
                    cb.geometry if cb is not None else _tucked(geo_b), e, p)
    return HeaderPose(_clock(s, t, e), island, compact)


def pose_at(motion: HeaderMotion, now: float) -> HeaderPose:
    """The header `now` seconds into the motion; exactly `target` once it has settled."""
    p = progress(motion, now)
    start, target = motion.start, motion.target
    if p >= 1.0 or (start.island is None and target.island is None):
        return target
    if _loses(start, target) and motion.from_rest:
        # The way out is the way in, backwards: the same poses in the opposite order.
        back = 1 - p
        pose = _blend(target, start, ease_out(back), back)
        return replace(pose, clock=_text_of(pose.clock, target.clock))
    pose = _blend(start, target, ease_out(p), p)
    return replace(pose, clock=_text_of(pose.clock, target.clock))


def _loses(start: HeaderPose, target: HeaderPose) -> bool:
    """Whether the move takes a slot away: its way there is the gaining move's, backwards."""
    return target.island is None or (start.compact is not None and target.compact is None)


def _text_of(clock: ClockPose | None, newest: ClockPose | None) -> ClockPose | None:
    """The clock shows the newest time even while it moves."""
    return clock if clock is None or newest is None else replace(clock, text=newest.text)


def follow(motion: HeaderMotion, target: HeaderPose, now: float) -> HeaderMotion:
    """A motion to `target` that starts from the pose `motion` is in at `now`."""
    return HeaderMotion(pose_at(motion, now), target, now, from_rest=False)


# ---- what a renderer keeps ---------------------------------------------------------------------------------------


def _slot_moves(a: IslandPose | None, b: IslandPose | None) -> bool:
    if a is None or b is None:
        return a is not b
    return a.key != b.key or a.geometry != b.geometry


def _moves(prev: HeaderPose, new: HeaderPose) -> bool:
    """Whether going from rest pose `prev` to `new` is a motion: either island comes, goes or changes activity or
    place. A clock tick, or new content in the same activities and places, is only a repaint."""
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
