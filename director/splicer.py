"""The splicer: owns the served `index.m3u8`.

Each AirPlay session is served from its own dir, `out_dir/<session id>/`, so the receiver never
sees the same URL twice (the id is a server-made uuid4 hex; opening a session removes the previous
one's dir). Each source pipeline writes its own ffmpeg playlist into `<session dir>/src-<n>/`. The
splicer tails the active one on the injected clock and re-publishes its segments in the session dir
under flat names (hardlinks, never copies: the HLS server serves flat names only), following
`splice_model`. A cut to a new source starts a discontinuity with that source's MAP. Once nothing a
retired source published is kept, its pipeline dir is removed.

Any error on a poll tick is logged and the tick retried on the next one; the model state is committed
only once a tick's links are in place, so a retry never skips or duplicates a segment.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import shutil
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from director import splice_model as sm
from director.clock import Clock
from director.remuxer import PLAYLIST, POLL_S, empty_dir

_LOGGER = logging.getLogger(__name__)
_TMP_NAME = ".index.tmp"  # the HLS server never serves dot names


class SpliceError(RuntimeError):
    """A source cannot be cut in: its playlist is missing or unreadable."""


class SpliceFs(Protocol):
    def read_text(self, path: Path) -> str | None: ...

    def link(self, src: Path, dst: Path) -> None: ...

    def write_atomic(self, path: Path, text: str) -> None: ...

    def unlink(self, path: Path) -> None: ...

    def empty(self, path: Path) -> None: ...

    def remove_dir(self, path: Path) -> None: ...


class RealFs:
    def read_text(self, path: Path) -> str | None:
        try:
            return path.read_text()
        except FileNotFoundError:
            return None

    def link(self, src: Path, dst: Path) -> None:
        with contextlib.suppress(FileExistsError):  # a retried tick: already linked
            os.link(src, dst)

    def write_atomic(self, path: Path, text: str) -> None:
        tmp = path.with_name(_TMP_NAME)
        tmp.write_text(text)
        os.replace(tmp, path)

    def unlink(self, path: Path) -> None:
        path.unlink(missing_ok=True)

    def empty(self, path: Path) -> None:
        empty_dir(path)

    def remove_dir(self, path: Path) -> None:
        shutil.rmtree(path, ignore_errors=True)


class Splicer:
    def __init__(self, out_dir: Path, clock: Clock, fs: SpliceFs | None = None, poll_s: float = POLL_S,
                 window: int = sm.WINDOW, base_url: Callable[[], str] | None = None,
                 new_session_id: Callable[[], str] = lambda: uuid.uuid4().hex) -> None:
        self._out = Path(out_dir)
        self._session: str | None = None
        self._base_url = base_url
        self._new_session_id = new_session_id
        self._clock = clock
        self.fs: SpliceFs = RealFs() if fs is None else fs
        self._poll_s = poll_s
        self._window = window
        self._state = sm.open_state(window)
        self._dirs: dict[int, Path] = {}
        self._task: asyncio.Task | None = None

    @property
    def session_dir(self) -> Path:
        """Where the open session's playlist and segments are published."""
        if self._session is None:
            raise RuntimeError("no session is open")
        return self._out / self._session

    def url(self) -> str:
        """The open session's playlist URL, on the receiver slot's current HLS address."""
        if self._base_url is None:
            raise RuntimeError("no HLS address is configured")
        return f"{self._base_url().rstrip('/')}/{self.session_dir.name}/{PLAYLIST}"

    def source_dir(self, src_id: int) -> Path:
        return self.session_dir / f"src-{src_id}"

    def open(self) -> None:
        """Start a new session's playlist: the previous session's dir removed, a fresh id and dir and model."""
        self._cancel()
        self._session = None
        self.fs.empty(self._out)
        self._session = self._new_session_id()
        self.fs.empty(self.session_dir)
        self._state = sm.open_state(self._window)
        self._dirs = {}
        self._task = asyncio.create_task(self._poll())

    async def close(self) -> None:
        task = self._cancel()
        if task is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._state = sm.open_state(self._window)
        self._dirs = {}
        self._session = None
        try:
            self.fs.empty(self._out)
        except OSError as exc:
            _LOGGER.warning("could not empty %s: %s", self._out, exc)

    def cut_to(self, src_id: int, src_dir: Path) -> None:
        """Splice `src_id` in now, from its newest ready segments. Raises SpliceError when its
        playlist is missing or unreadable, OSError when its files cannot be published."""
        playlist = sm.parse_source_playlist(self.fs.read_text(src_dir / PLAYLIST) or "")
        if playlist is None:
            raise SpliceError(f"no playlist to cut to in {src_dir.name}")
        dirs = {**self._dirs, src_id: src_dir}
        state, ops = sm.cut_to(self._state, src_id, playlist)
        self._commit(state, ops, dirs)
        _LOGGER.info("spliced in source %d", src_id)

    # ---- internals -----------------------------------------------------------------------

    def _cancel(self) -> asyncio.Task | None:
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
        return task

    async def _poll(self) -> None:
        while True:
            await self._clock.sleep(self._poll_s)
            try:
                self._tick()
            except OSError as exc:
                _LOGGER.warning("splice tick failed, retrying: %s", exc)
            except Exception:  # noqa: BLE001 - one bad tick must never end the session's playlist
                _LOGGER.exception("splice tick failed unexpectedly, retrying")

    def _tick(self) -> None:
        active = self._state.active
        if active is None:
            return
        text = self.fs.read_text(self._dirs[active] / PLAYLIST)
        state, ops = sm.advance(self._state, sm.parse_source_playlist(text or ""))
        if state != self._state:
            self._commit(state, ops, self._dirs)

    def _commit(self, state: sm.SpliceState, ops: tuple[sm.Op, ...], dirs: dict[int, Path]) -> None:
        if state.target > self._state.target:
            _LOGGER.warning("TARGETDURATION raised mid-session from %d to %d s (RFC 8216 6.2.1): a segment "
                            "is longer than the fixed target", self._state.target, state.target)
        for op in ops:
            if isinstance(op, sm.Link):
                self.fs.link(dirs[op.src] / op.name, self.session_dir / op.out_name)
        self.fs.write_atomic(self.session_dir / PLAYLIST, sm.render(state))
        self._state, self._dirs = state, dirs
        for op in ops:
            if isinstance(op, sm.Delete):
                self.fs.unlink(self.session_dir / op.out_name)
        self._drop_spent_dirs()

    def _drop_spent_dirs(self) -> None:
        kept = {e.src for e in (*self._state.window, *self._state.retired)} | {self._state.active}
        for src_id in [s for s in self._dirs if s not in kept]:
            self.fs.remove_dir(self._dirs.pop(src_id))
