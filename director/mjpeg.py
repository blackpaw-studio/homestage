"""Split an MJPEG (multipart/x-mixed-replace) byte stream into whole parts.

The camera pump writes ffmpeg only whole parts, so a part it sends again (to keep a still camera's
video moving) can never land in the middle of a half-written one.
"""

from __future__ import annotations

import re

MAX_PART_BYTES = 16 * 1024 * 1024  # far past any camera frame; a stream that never closes a part is junk

_FIRST_BOUNDARY = re.compile(rb"(?:^|\n)(--[^\r\n]+)\r?\n")
_HEADER_END = re.compile(rb"\r?\n\r?\n")
_CONTENT_LENGTH = re.compile(rb"^content-length:[ \t]*(\d+)[ \t]*\r?$", re.IGNORECASE | re.MULTILINE)


class MjpegParts:
    """Feed it raw chunks; it returns each part once it is complete, as boundary line, headers, body
    and a closing CRLF. The boundary is learnt from the stream's first `--` line, so a camera's own
    boundary works whatever the Content-Type header says. A part ends at its Content-Length or,
    without one, where the next part begins. Bytes outside a part are dropped, and so is a part
    larger than `max_part`."""

    def __init__(self, max_part: int = MAX_PART_BYTES) -> None:
        self._buf = bytearray()
        self._boundary: bytes | None = None
        self._max = max_part

    def feed(self, data: bytes) -> list[bytes]:
        self._buf += data
        parts = []
        while (found := self._next()) is not None:
            parts.append(found)
        if len(self._buf) > self._max:
            self._buf.clear()  # an unterminated part: drop it and wait for the next boundary
        return parts

    def _next(self) -> bytes | None:
        while True:
            if self._boundary is None and not self._learn_boundary():
                return None
            if not self._skip_to_boundary():
                return None
            head = _HEADER_END.search(self._buf)
            if head is None:
                return None
            length = _CONTENT_LENGTH.search(self._buf, 0, head.start() + 1)
            if length is not None and int(length.group(1)) > self._max:
                del self._buf[:head.end()]  # never buffer a part that large; its body is skipped as junk
                continue
            return self._take(head.end(), None if length is None else int(length.group(1)))

    def _take(self, body_at: int, length: int | None) -> bytes | None:
        if length is not None:
            if len(self._buf) < body_at + length:
                return None
            body_end = next_at = body_at + length
        else:
            next_at = self._find_boundary(max(1, body_at - 1))
            if next_at < 0:
                return None
            body_end = next_at - (2 if self._buf[next_at - 2:next_at] == b"\r\n" else 1)
            body_end = max(body_at, body_end)
        found = bytes(self._buf[:body_end]) + b"\r\n"
        del self._buf[:next_at]
        return found

    def _learn_boundary(self) -> bool:
        match = _FIRST_BOUNDARY.search(self._buf)
        if match is None:
            return False
        self._boundary = match.group(1)
        return True

    def _skip_to_boundary(self) -> bool:
        """Drop everything before the next boundary line; False if there is none yet."""
        at = self._find_boundary(0)
        if at < 0:
            assert self._boundary is not None
            keep = len(self._boundary)  # a boundary may be split across chunks
            del self._buf[:max(0, len(self._buf) - keep)]
            return False
        del self._buf[:at]
        return True

    def _find_boundary(self, start: int) -> int:
        """Where the next boundary line starts, at or after `start`; -1 if there is none."""
        assert self._boundary is not None
        if start == 0 and self._buf.startswith(self._boundary):
            return 0
        at = self._buf.find(b"\n" + self._boundary, max(0, start - 1))
        return -1 if at < 0 else at + 1
