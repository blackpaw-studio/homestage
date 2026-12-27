"""The splicer's playlist model: one live HLS playlist fed by a sequence of source pipelines. Pure.

Each source is an ffmpeg HLS pipeline writing its own playlist in its own directory. The model
re-publishes the active source's segments under flat, source-prefixed names with a monotonic
MEDIA-SEQUENCE, and marks every cut to a new source with EXT-X-DISCONTINUITY plus that source's
EXT-X-MAP. It owns the sliding window and decides when files may go: a segment is deleted one
full window after it leaves the playlist (RFC 8216 §6.2.2: removed segments stay fetchable for
about one playlist duration), an init file once nothing kept refers to it.

No I/O and no clock: functions take and return frozen values plus the file operations
(`Link`, `Delete`) the shell must apply. Links go before the render that references them,
deletes after it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal
from typing import Union

# A receiver whose network drops for a moment resumes where it was, and stays that far behind for good. Once its
# segment has left the window it goes back to the live edge instead, so the window is also the most it can lag.
WINDOW = 6
TAKE_LAST = 3  # remuxer.CARD_READY_SEGMENTS: what a source has when it is cut in
# TARGETDURATION as a session opens: a card's segment length (remuxer.CARD_SEGMENT_S). Players stay three of these
# behind the live edge: 3 s of a card's 6 s window. A camera or stream cuts longer segments and raises it when it
# comes in; it never goes down again. RFC 8216 §6.2.1 says it MUST NOT change; receivers have taken the raise in
# practice, and pinning it at a stream's length would put every card twice as far behind.
SPLICE_TARGET_DURATION = 1
_SAFE_URI = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*$")  # flat names only, as hls_server serves


@dataclass(frozen=True)
class SourceSegment:
    seq: int
    uri: str
    duration: float


@dataclass(frozen=True)
class SourcePlaylist:
    """What one source pipeline's ffmpeg playlist says right now."""

    init_uri: str
    media_sequence: int
    target: int | None
    segments: tuple[SourceSegment, ...]


@dataclass(frozen=True)
class Entry:
    """One segment of the served playlist."""

    seq: int
    src: int
    out_uri: str
    init_out: str
    duration: float
    discontinuity: bool


@dataclass(frozen=True)
class Link:
    """Publish `src`'s file `name` in the served root as `out_name` (a hardlink, never a copy)."""

    src: int
    name: str
    out_name: str


@dataclass(frozen=True)
class Delete:
    out_name: str


Op = Union[Link, Delete]


@dataclass(frozen=True)
class SpliceState:
    window: tuple[Entry, ...]
    next_seq: int  # MEDIA-SEQUENCE the next appended entry gets
    disc_seq: int  # EXT-X-DISCONTINUITY-SEQUENCE: discontinuities evicted from the window
    active: int | None
    last_src_seq: int  # the active source's newest sequence already appended
    target: int  # TARGETDURATION: fixed per session (RFC 8216 §6.2.1); raised only as an overflow guard
    retired: tuple[Entry, ...]  # evicted, kept on disk until a full window has passed
    size: int = WINDOW
    pending_disc: bool = False  # the next appended entry starts a new source


def open_state(window: int = WINDOW, target: int = SPLICE_TARGET_DURATION) -> SpliceState:
    """A new session's playlist. `target` is its TARGETDURATION from the first render on; it only
    rises if a segment would otherwise be under-declared (the shell warns when that happens)."""
    return SpliceState(window=(), next_seq=0, disc_seq=0, active=None, last_src_seq=-1,
                       target=target, retired=(), size=window)


def init_name(src: int) -> str:
    return f"s{src}-init.mp4"


def out_name(src: int, uri: str) -> str:
    return f"s{src}-{uri}"


# ---- parsing ---------------------------------------------------------------------------------


def _attr(line: str, key: str) -> str | None:
    match = re.search(rf'{key}="([^"]*)"', line)
    return match.group(1) if match else None


def _parse_lines(lines: list[str]) -> SourcePlaylist | None:
    init, media_seq, target = None, 0, None
    segments: list[SourceSegment] = []
    duration: float | None = None
    for line in lines[1:]:
        if line.startswith("#EXT-X-MAP:"):
            init = init or _attr(line, "URI")
        elif line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            media_seq = int(line.split(":", 1)[1])
        elif line.startswith("#EXT-X-TARGETDURATION:"):
            target = int(line.split(":", 1)[1])
        elif line.startswith("#EXTINF:"):
            duration = float(line.split(":", 1)[1].split(",", 1)[0])
        elif line and not line.startswith("#"):
            if duration is None or not _SAFE_URI.match(line):
                return None
            segments.append(SourceSegment(media_seq + len(segments), line, duration))
            duration = None
    if init is None or not _SAFE_URI.match(init) or duration is not None:
        return None  # no init yet, an unsafe name, or a trailing EXTINF without its URI (partial)
    return SourcePlaylist(init, media_seq, target, tuple(segments))


def parse_source_playlist(text: str) -> SourcePlaylist | None:
    """The source playlist, or None for text that is partial, garbage or names unsafe files."""
    lines = [line.strip() for line in text.splitlines()]
    if not lines or lines[0] != "#EXTM3U":
        return None
    try:
        return _parse_lines(lines)
    except ValueError:
        return None


# ---- transitions -----------------------------------------------------------------------------


def _rounded(duration: float) -> int:
    """EXTINF rounded to the nearest integer, the value RFC 8216 §4.3.3.1 bounds by TARGETDURATION."""
    return int(Decimal(str(duration)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _append(state: SpliceState, segments: tuple[SourceSegment, ...]) -> tuple[SpliceState, tuple[Op, ...]]:
    src = state.active
    assert src is not None
    entries, links = list(state.window), []
    next_seq, pending, target = state.next_seq, state.pending_disc, state.target
    for seg in segments:
        name = out_name(src, seg.uri)
        links.append(Link(src, seg.uri, name))
        entries.append(Entry(next_seq, src, name, init_name(src), seg.duration, pending))
        next_seq, pending = next_seq + 1, False
        target = max(target, _rounded(seg.duration))
    last = segments[-1].seq if segments else state.last_src_seq
    evicted = entries[: max(0, len(entries) - state.size)]
    kept = tuple(entries[len(evicted):])
    disc_seq = state.disc_seq + sum(1 for e in evicted if e.discontinuity)
    grown = replace(state, window=kept, next_seq=next_seq, disc_seq=disc_seq, last_src_seq=last,
                    target=target, retired=(*state.retired, *evicted), pending_disc=pending)
    swept, deletes = _sweep(grown)
    return swept, (*links, *deletes)


def _sweep(state: SpliceState) -> tuple[SpliceState, tuple[Delete, ...]]:
    """Delete retired segments a full window past eviction, and init files nothing kept uses."""
    # An entry leaves the window when next_seq passes seq + size; it goes a further `size` later.
    horizon = state.next_seq - 2 * state.size
    gone = tuple(e for e in state.retired if e.seq < horizon)
    retired = tuple(e for e in state.retired if e.seq >= horizon)
    if not gone:
        return state, ()
    swept = replace(state, retired=retired)
    in_use = _inits_in_use(swept)
    dead_inits = sorted({e.init_out for e in gone} - in_use)
    return swept, (*(Delete(e.out_uri) for e in gone), *(Delete(n) for n in dead_inits))


def _inits_in_use(state: SpliceState) -> set[str]:
    used = {e.init_out for e in (*state.window, *state.retired)}
    return used | ({init_name(state.active)} if state.active is not None else set())


def advance(state: SpliceState, playlist: SourcePlaylist | None) -> tuple[SpliceState, tuple[Op, ...]]:
    """Append the active source's segments newer than the last one taken. Gaps (segments the
    source dropped before we saw them) are skipped; nothing is reordered or taken twice."""
    if state.active is None or playlist is None:
        return state, ()
    if playlist.target is not None and playlist.target > state.target:
        state = replace(state, target=playlist.target)
    fresh = tuple(s for s in playlist.segments if s.seq > state.last_src_seq)
    if not fresh:
        return state, ()
    return _append(state, fresh)


def cut_to(state: SpliceState, src: int, playlist: SourcePlaylist,
           take_last: int = TAKE_LAST) -> tuple[SpliceState, tuple[Op, ...]]:
    """Make `src` the active source, starting from its newest `take_last` segments. Every cut but
    the first in a session starts with a discontinuity and the new source's MAP. `src` must be
    new to this session (the runner numbers source dirs with a counter)."""
    old = state.active
    newest = playlist.segments[-take_last:] if take_last > 0 else ()
    start_after = newest[0].seq - 1 if newest else playlist.media_sequence + len(playlist.segments) - 1
    switched = replace(state, active=src, last_src_seq=start_after,
                       pending_disc=state.pending_disc or old is not None or bool(state.window))
    switched, ops = advance(switched, playlist)
    init_link = Link(src, playlist.init_uri, init_name(src))
    orphan = () if old is None or init_name(old) in _inits_in_use(switched) else (Delete(init_name(old)),)
    return switched, (init_link, *ops, *orphan)


# ---- rendering -------------------------------------------------------------------------------


def _map(init_out: str) -> str:
    return f'#EXT-X-MAP:URI="{init_out}"'


def render(state: SpliceState) -> str:
    """The served playlist. Never ENDLIST: the session lives until the director stops it."""
    first = state.window[0].seq if state.window else state.next_seq
    lines = ["#EXTM3U", "#EXT-X-VERSION:7", f"#EXT-X-TARGETDURATION:{state.target}",
             f"#EXT-X-MEDIA-SEQUENCE:{first}", f"#EXT-X-DISCONTINUITY-SEQUENCE:{state.disc_seq}"]
    for i, entry in enumerate(state.window):
        if entry.discontinuity:
            lines.append("#EXT-X-DISCONTINUITY")
        if i == 0 or entry.discontinuity:
            lines.append(_map(entry.init_out))
        lines += [f"#EXTINF:{entry.duration:.3f},", entry.out_uri]
    return "\n".join(lines) + "\n"
