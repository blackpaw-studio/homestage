"""The scripted delivery trace: per-frame invariants over a real CardFeed on a fake clock."""

from __future__ import annotations

import asyncio
import math
from datetime import datetime, timezone

import pytest

from director.card.camera import EASE_TAU_S, GAP_S, MAX_DZ, WORLD
from director.card.feed import MIN_RENDER_INTERVAL_S, REFRESH_S
from director.card.delivery_phase import PHASES
from tests.card_trace import run_trace

# The fixture renders ~300 real frames: ~4 s on an M4 Pro, a few times that on a 2-core CI runner. A
# timeout inside it fails the run (tests/card_trace.py surfaces it) instead of hanging.
TRACE_BUDGET_S = 60
pytestmark = pytest.mark.timeout(TRACE_BUDGET_S)

TRACE_START = datetime(2026, 12, 6, 0, 9, 0, tzinfo=timezone.utc)  # the order settles ~18 s before a minute turns
MARKER_TOL_PX = 1
FLICKER_S = 1.0


@pytest.fixture(scope="module")
def trace():
    return asyncio.run(run_trace(TRACE_START))


class FeedKilled(BaseException):
    """Anything that gets past the feed's `except Exception`, like pytest-timeout's Failed (a BaseException)."""


def test_the_trace_fails_rather_than_hangs_when_the_feed_dies_mid_animation(monkeypatch):
    import tests.card_trace as card_trace

    class DiesWhileAnimating(card_trace.CardRenderer):
        animating = 0

        def render(self, *args, **kwargs):
            if self.animating >= 3:
                raise FeedKilled
            result = super().render(*args, **kwargs)
            self.animating += result.animating
            return result

    monkeypatch.setattr(card_trace, "CardRenderer", DiesWhileAnimating)
    with pytest.raises(FeedKilled):
        asyncio.run(run_trace(TRACE_START))


def test_trace_walks_all_four_phases_in_order(trace):
    phases = [f.phase for f in trace.frames]
    seen = list(dict.fromkeys(phases))
    assert seen == list(PHASES)
    assert all(PHASES.index(b) >= PHASES.index(a) for a, b in zip(phases, phases[1:]))


def test_trace_courier_marker_is_painted_on_its_projection_every_frame(trace):
    measured = [f for f in trace.frames if f.expected is not None]
    assert len(measured) >= 0.95 * len(trace.frames)
    for f in measured:
        assert f.painted is not None, f"no courier core at t={f.t}"
        dx, dy = f.painted[0] - f.expected[0], f.painted[1] - f.expected[1]
        assert abs(dx) <= MARKER_TOL_PX and abs(dy) <= MARKER_TOL_PX, (f.t, f.painted, f.expected)


def test_trace_zoom_is_continuous(trace):
    zooms = [f.zoom for f in trace.frames if f.zoom is not None]
    assert all(abs(b - a) <= MAX_DZ + 1e-9 for a, b in zip(zooms, zooms[1:]))


def test_trace_every_phase_change_crossfades_over_at_least_two_frames(trace):
    for old, new in zip(PHASES, PHASES[1:]):
        mid = [f for f in trace.frames if f.phase == new and f.fade_old == old and 0 < f.fade < 1]
        assert len(mid) >= 2, (old, new, len(mid))


def test_trace_never_flips_back_within_a_second(trace):
    shown = [(f.t, f.phase if f.fade >= 0.5 else f.fade_old) for f in trace.frames]
    for i, (t0, a) in enumerate(shown):
        later = [(t, p) for t, p in shown[i + 1:] if t - t0 <= FLICKER_S]
        changed = next((j for j, (_, p) in enumerate(later) if p != a), None)
        if changed is not None:
            assert all(p != a for _, p in later[changed:]), f"{a} came back within {FLICKER_S}s at {t0}"


def test_trace_frames_come_at_the_frame_rate_while_animating(trace):
    gaps = [b.t - a.t for a, b in zip(trace.frames, trace.frames[1:]) if a.animating]
    assert gaps and all(g == pytest.approx(MIN_RENDER_INTERVAL_S) for g in gaps)


def test_trace_once_settled_it_does_not_render_until_the_next_tick(trace):
    assert trace.renders_while_quiet == 0
    assert trace.renders_at_tick == 1


def test_trace_the_minute_tick_still_moves_the_clock(trace):
    assert trace.quiet_until - trace.frames[-2].t < REFRESH_S  # the tick, not the 30 s refresh, came first
    assert trace.tick_clock != trace.clock_before_tick


PAN_SLACK_PX = 1.0  # one frame px (1088 units) of float slack


def test_trace_the_camera_centre_eases_and_never_jumps(trace):
    """Each frame closes at most one frame's exponential share of the gap to the target, in both
    axes, so neither a GPS fix nor a quiet spell before it can jolt the map (1088 px, frame zoom)."""
    share = 1 - math.exp(-MIN_RENDER_INTERVAL_S / EASE_TAU_S)
    pairs = [(a, b) for a, b in zip(trace.frames, trace.frames[1:])
             if a.camera and b.camera and b.target and b.t - a.t <= GAP_S]
    assert pairs
    for a, b in pairs:
        scale = 2 ** b.zoom
        step = math.hypot(_dx(a.camera.cx, b.camera.cx) * scale, (b.camera.cy - a.camera.cy) * scale)
        gap = math.hypot(_dx(a.camera.cx, b.target.cx) * scale, (b.target.cy - a.camera.cy) * scale)
        assert step <= share * gap + PAN_SLACK_PX or b.camera == b.target and gap < 2, (b.t, step, gap)


def test_trace_includes_quiet_spells_before_gps_fixes(trace):
    quiet = [b for a, b in zip(trace.frames, trace.frames[1:]) if b.t - a.t > 5 * MIN_RENDER_INTERVAL_S]
    assert quiet, "the scenario should settle between production-cadence fixes"


def _dx(a: float, b: float) -> float:
    d = b - a
    return d - WORLD * round(d / WORLD)
