"""The live feed of an event card.

What the feed shows, and what moves it, is the card's show: a birthday's (`_Birthday`, its entrance and songs) or
New Year's (`new_year.show`, the wall clock and an entity).

It has no loop or timer of its own. The remuxer asks for a frame at the encoder's rate; each ask hands back the frame
that is ready and starts drawing the next one, for the moment it will be seen. A drawing that takes too long is seen
as a repeated frame, after which the show is again where the wall clock says. Frames are drawn on a thread of the
feed's own, so neither a preview nor another card can hold one up; the setup and each song's picture are drawn on the
shared pool.

Nothing that goes wrong after the start ends the show: it is logged, the last good frame stays up and the next ask
tries again.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Any

from director.card.event.choreography import SONG_FADE_S, next_t
from director.card.event.model import EventKit, EventSpec, Song
from director.card.event.new_year.show import NewYearShow
from director.card.event.scene import SONG_FROM_S, Scene
from director.card.event.song import SongGate, advance
from director.card.event.song_layer import NO_SONG, SongLayer, SongView
from director.card.render import RenderResult
from director.card.render_pool import RenderLane, RenderPool, RenderRefused
from director.clock import Clock

_LOGGER = logging.getLogger(__name__)

ERROR_LOG_S = 60.0  # a fault is logged at most this often
STATS_LOG_S = 300.0
_TIMES_KEPT = 4500  # five minutes of frames


@dataclass(frozen=True)
class FrameTime:
    """What one frame took to draw."""

    t: float  # its moment of the show
    wall_ms: float
    cpu_ms: float


@dataclass(frozen=True)
class FeedStats:
    frames: int  # drawn
    late: int  # asks that found the next frame still being drawn, and so repeated one
    times: tuple[FrameTime, ...]  # the latest frames'

    @property
    def p95_ms(self) -> float:
        return sorted(f.wall_ms for f in self.times)[int(len(self.times) * .95)] if self.times else 0.0


class _EventRenderer:
    """The scene as an inner renderer, so the shared header can be painted over it."""

    def __init__(self, scene: Any) -> None:
        self._scene = scene

    def render(self, now: datetime, t: float, cue: Any) -> RenderResult:
        """`cue` is what the show gives its scene besides the time: a birthday's song, or when New Year stops."""
        return RenderResult(self._scene.frame(t, cue), None, (), animating=True)


@dataclass(frozen=True)
class _Drawn:
    frame: bytes
    took: FrameTime


def _draw(renderer: Any, now: datetime, t: float, cue: Any) -> _Drawn:
    wall, cpu = time.perf_counter(), time.thread_time()
    frame = renderer.render(now, t, cue).image.tobytes()
    return _Drawn(frame, FrameTime(t, (time.perf_counter() - wall) * 1000, (time.thread_time() - cpu) * 1000))


class _Birthday:
    """A birthday's show: it plays from its beginning, or carries on if it was just on screen, and follows the song.
    Loop-only; `cue` is the song area."""

    def __init__(self, source_id: str, spec: EventSpec, kit: EventKit, pool: RenderPool,
                 report: Callable[[str, Exception], None]) -> None:
        self._source_id = source_id
        self._spec = spec
        self._kit = kit
        self._pool = pool
        self._report = report
        self._epoch = 0.0  # when the show began, on the monotonic clock
        self._gate = SongGate()
        self._song: Song | None = None  # the one `cue` shows or is changing to
        self.cue = NO_SONG
        self._built: tuple[Song, SongLayer | None] | None = None  # the latest song's picture, once drawn
        self._building: asyncio.Task | None = None

    def setup(self) -> tuple[Callable, EventSpec, int]:
        return Scene, self._spec, self._kit.size

    def headed(self, inner: Any) -> Any:
        return self._kit.headed(inner)

    def begin(self, mono: float) -> float:
        self._epoch = self._kit.sessions.begin(self._source_id, mono)
        return mono - self._epoch

    def touch(self, mono: float) -> None:
        self._kit.sessions.touch(self._source_id, mono)

    def advance(self, mono: float, t: float) -> float:
        t = next_t(t, mono - self._epoch)
        try:
            self._follow_song(mono, t)
        except Exception as exc:  # the show goes on with the song it has
            self._report("song", exc)
        return t

    def tasks(self) -> tuple[asyncio.Task, ...]:
        """What is still being drawn; it is given up."""
        task, self._building = self._building, None
        self.cue, self._built = NO_SONG, None
        return () if task is None else (task,)

    def _follow_song(self, mono: float, t: float) -> None:
        """Move the song area towards what the player is playing. A change waits for the one before it to finish, so
        songs skipped past in the meantime are never drawn."""
        live, player = self._kit.live, self._spec.player
        if live is None or player is None:
            return
        self._gate = advance(self._gate, live.state(player), live.artwork(player), mono)
        song = self._gate.shown
        if song == self._song or t < self.cue.since + SONG_FADE_S:
            return
        if song is None:
            self._change(None, None, t)
        elif self._built is not None and self._built[0] == song:
            self._change(song, self._built[1], t)
        elif self._building is None:
            self._building = asyncio.get_running_loop().create_task(self._build(song))

    def _change(self, song: Song | None, layer: SongLayer | None, t: float) -> None:
        self._song, self._built = song, None
        if layer is not None or self.cue.new is not None:
            self.cue = SongView(self.cue.new, layer, max(t, SONG_FROM_S))

    async def _build(self, song: Song) -> None:
        layer = None
        try:
            layer = await self._pool.run("event_setup", SongLayer.build, song)
        except RenderRefused:
            return
        except Exception as exc:  # shown as no song; the next one gets its own try
            self._report("song", exc)
        finally:
            self._building = None
        self._built = (song, layer)


class EventFeed:
    def __init__(self, source_id: str, spec: EventSpec, kit: EventKit, clock: Clock, pool: RenderPool,
                 delay: Callable[[], float] | None = None) -> None:
        """`delay` reads New Year's playback delay as it is now; a birthday has none."""
        self._source_id = source_id
        if spec.kind == "new_year":
            self._show: Any = NewYearShow(source_id, spec, kit, clock, delay or (lambda: spec.playback_delay_s),
                                          self._report)
        else:
            self._show = _Birthday(source_id, spec, kit, pool, self._report)
        self._clock = clock
        self._pool = pool  # shared with every other card
        self._frames = kit.frame_pool()
        self._lane = RenderLane(self._frames)
        self._renderer: Any = None
        self._frame: bytes | None = None
        self._t = 0.0  # the moment of the show last drawn
        self._drawing: asyncio.Task | None = None
        self._drawn = self._late = 0
        self._times: deque[FrameTime] = deque(maxlen=_TIMES_KEPT)
        self._error_at = -ERROR_LOG_S
        self._stats_at = 0.0
        self.start_s = 0.0  # how long the start took

    async def start(self) -> None:
        """Set the scene and draw the first frame. If either fails, or the start is cancelled, everything is let go
        again: the director tries a failed source over and over, and each try has a thread of its own."""
        began = self._clock.monotonic()
        try:
            scene = await self._pool.run("event_setup", *self._show.setup())
            self._renderer = self._show.headed(_EventRenderer(scene))
            mono = self._clock.monotonic()
            self._t = self._show.begin(mono)
            self._stats_at = mono
            self._publish(await self._lane.run("event", self._job()))
            self.start_s = self._clock.monotonic() - began
        except BaseException:
            await self.stop()
            raise

    async def stop(self) -> None:
        """Let everything go. Safe to call twice, and after a start that failed."""
        drained = False
        try:
            await self._lane.close()  # the frame in hand is finished; it is never published
            drained = True
        finally:  # a thread still at work ends after its frame; waiting for it here would block the loop
            self._frames.executor.shutdown(wait=drained)
        tasks = [task for task in (self._drawing, *self._show.tasks()) if task is not None]
        self._drawing = None
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._renderer is not None and self._drawn:
            self._log_stats()
        self._renderer = None

    def frame_bytes(self) -> bytes:
        """The latest frame as raw RGB bytes; the next one is started if none is being drawn."""
        if self._frame is None:
            raise RuntimeError("the event feed has not started")
        frame = self._frame
        if self._renderer is not None:
            self._look()
        return frame

    def stats(self) -> FeedStats:
        return FeedStats(self._drawn, self._late, tuple(self._times))

    def _look(self) -> None:
        mono = self._clock.monotonic()
        self._show.touch(mono)
        if mono - self._stats_at >= STATS_LOG_S:
            self._stats_at = mono
            self._log_stats()
        if self._drawing is not None:
            self._late += 1
            return
        try:
            self._t = self._show.advance(mono, self._t)
        except Exception as exc:  # never into the encoder's loop: the moment stays where it was
            self._report("show", exc)
        self._drawing = asyncio.get_running_loop().create_task(self._draw_next(self._job()))

    def _job(self) -> Any:
        return partial(_draw, self._renderer, self._clock.now(), self._t, self._show.cue)

    async def _draw_next(self, job: Any) -> None:
        try:
            self._publish(await self._lane.run("event", job))
        except RenderRefused:  # shutting down: keep the last frame
            pass
        except Exception as exc:
            self._report("render", exc)
        finally:
            self._drawing = None

    def _publish(self, drawn: _Drawn) -> None:
        self._frame = drawn.frame
        self._drawn += 1
        self._times.append(drawn.took)

    def _report(self, what: str, exc: Exception) -> None:
        mono = self._clock.monotonic()
        if mono - self._error_at >= ERROR_LOG_S:
            self._error_at = mono
            _LOGGER.warning("event card %s failed: source=%s: %s", what, self._source_id, type(exc).__name__,
                            exc_info=exc)

    def _log_stats(self) -> None:
        stats = self.stats()
        _LOGGER.info("event card: source=%s start_s=%.1f frames=%d late=%d p95_ms=%.0f", self._source_id, self.start_s,
                     stats.frames, stats.late, stats.p95_ms)
