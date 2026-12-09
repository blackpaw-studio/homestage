"""MjpegParts: an MJPEG byte stream in, whole parts out, however the bytes were chunked."""

from __future__ import annotations

from director.mjpeg import MjpegParts


def part(body: bytes, boundary: bytes = b"--frameboundary", length: bool = True) -> bytes:
    """One part the way Home Assistant writes it: boundary, headers, the JPEG and a CRLF."""
    headers = b"Content-Type: image/jpeg\r\n" + (b"Content-Length: %d\r\n" % len(body) if length else b"")
    return boundary + b"\r\n" + headers + b"\r\n" + body + b"\r\n"


ONE, TWO = b"\xff\xd8one\r\n\xff\xd9", b"\xff\xd8two-longer\xff\xd9"


def feed_bytewise(splitter: MjpegParts, data: bytes) -> list[bytes]:
    return [p for i in range(len(data)) for p in splitter.feed(data[i:i + 1])]


def test_parts_come_out_whole_however_the_stream_is_chunked():
    stream = part(ONE) + part(TWO)
    assert feed_bytewise(MjpegParts(), stream) == [part(ONE), part(TWO)]
    assert MjpegParts().feed(stream) == [part(ONE), part(TWO)]


def test_a_part_with_a_content_length_is_out_as_soon_as_its_body_is_in():
    # A still camera may not send the next part for minutes; its frame must not wait for it.
    assert MjpegParts().feed(part(ONE)[:-2]) == [part(ONE)]


def test_without_a_content_length_a_part_ends_where_the_next_begins():
    splitter = MjpegParts()
    assert splitter.feed(part(ONE, length=False)) == []
    assert splitter.feed(part(TWO, length=False)) == [part(ONE, length=False)]


def test_the_boundary_is_learnt_from_the_stream_and_bytes_outside_a_part_are_dropped():
    stream = b"preamble\r\n" + part(ONE, b"--myboundary") + b"junk" + part(TWO, b"--myboundary")
    assert feed_bytewise(MjpegParts(), stream) == [part(ONE, b"--myboundary"), part(TWO, b"--myboundary")]


def test_an_oversized_part_is_dropped_and_the_next_one_still_comes_through():
    big = b"\xff\xd8" + b"x" * 200 + b"\xff\xd9"
    splitter = MjpegParts(max_part=100)
    assert splitter.feed(part(big)) == []
    assert splitter.feed(part(ONE)) == [part(ONE)]
