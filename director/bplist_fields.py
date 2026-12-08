"""A bounded reader for a few top-level fields of an untrusted binary plist (bplist00).

plistlib decodes the whole document, and distinct object refs that share one offset are each
decoded again, so a 36 KB body can allocate 30 MB. This reader walks only the top-level
dict's keys (header bytes, no decoding past a short key) and decodes just the values asked
for, as strings or data. The dict may have at most `max_objects` entries, and each key or
value ref is decoded at most once, even when the decode fails, so work and memory stay
proportional to the body, which the caller caps.
"""

from __future__ import annotations

import struct

HEADER = b"bplist00"
TRAILER_SIZE = 32
MAX_KEY_BYTES = 64  # longer keys can't be one we want, so they're never decoded

_ASCII, _UTF16, _DATA, _DICT, _INT = 0x5, 0x6, 0x4, 0xD, 0x1


class BplistError(ValueError):
    pass


class _Doc:
    def __init__(self, body: bytes, max_objects: int) -> None:
        if len(body) < len(HEADER) + TRAILER_SIZE or not body.startswith(HEADER):
            raise BplistError("not a bplist00")
        off_size, self.ref_size, count, top, table = struct.unpack(">6xBBQQQ", body[-TRAILER_SIZE:])
        end = len(body) - TRAILER_SIZE
        if not (1 <= off_size <= 8 and 1 <= self.ref_size <= 8 and 1 <= count <= max_objects and top < count):
            raise BplistError("bad trailer")
        if table < len(HEADER) or table + count * off_size > end:
            raise BplistError("offset table out of bounds")
        self.body, self.end = body, table  # objects live between the header and the offset table
        self.offsets = [int.from_bytes(body[table + i * off_size:table + (i + 1) * off_size], "big")
                        for i in range(count)]
        self.top = top
        self.max_objects = max_objects

    def _byte(self, pos: int) -> int:
        if not len(HEADER) <= pos < self.end:
            raise BplistError("object out of bounds")
        return self.body[pos]

    def _object(self, ref: int) -> tuple[int, int, int]:
        """(type, count, start of payload) for object `ref`, reading only its header."""
        if not 0 <= ref < len(self.offsets):
            raise BplistError("bad ref")
        pos = self.offsets[ref]
        marker = self._byte(pos)
        kind, count, pos = marker >> 4, marker & 0xF, pos + 1
        if kind in (_ASCII, _UTF16, _DATA, _DICT) and count == 0xF:
            int_marker = self._byte(pos)
            if int_marker >> 4 != _INT or int_marker & 0xF > 3:
                raise BplistError("bad length")
            width = 1 << (int_marker & 0xF)
            if pos + 1 + width > self.end:
                raise BplistError("length out of bounds")
            count = int.from_bytes(self.body[pos + 1:pos + 1 + width], "big")
            pos += 1 + width
        return kind, count, pos

    def _bytes(self, start: int, size: int) -> bytes:
        if size < 0 or start + size > self.end:
            raise BplistError("payload out of bounds")
        return self.body[start:start + size]

    def text(self, ref: int, limit: int) -> str | None:
        """An ASCII or UTF-16 string no longer than `limit` bytes, else None."""
        kind, count, start = self._object(ref)
        size = count * 2 if kind == _UTF16 else count
        if kind not in (_ASCII, _UTF16) or size > limit:
            return None
        raw = self._bytes(start, size)
        try:
            return raw.decode("ascii" if kind == _ASCII else "utf-16-be")
        except UnicodeDecodeError:
            return None

    def data(self, ref: int) -> bytes | None:
        kind, count, start = self._object(ref)
        return self._bytes(start, count) if kind == _DATA else None

    def top_dict(self) -> list[tuple[int, int]]:
        kind, count, start = self._object(self.top)
        if kind != _DICT:
            raise BplistError("top object is not a dict")
        if count > self.max_objects:  # entries may alias, so the object cap alone doesn't bound them
            raise BplistError("too many entries")
        refs = self._bytes(start, 2 * count * self.ref_size)
        n = self.ref_size
        ids = [int.from_bytes(refs[i * n:(i + 1) * n], "big") for i in range(2 * count)]
        return list(zip(ids[:count], ids[count:]))


def read_fields(body: bytes, strings: set[str], datas: set[str], max_objects: int) -> dict[str, str | bytes]:
    """The asked-for top-level fields that are present with the right type (strings or data).

    Raises BplistError for a malformed document or one over `max_objects` objects.
    """
    doc = _Doc(body, max_objects)
    wanted = strings | datas
    out: dict[str, str | bytes] = {}
    keys: dict[int, str | None] = {}
    # (value ref, as string) -> its decoded value, None when the decode failed: each ref is decoded
    # once, and writers dedupe equal values, so several keys may share one ref.
    values: dict[tuple[int, bool], str | bytes | None] = {}
    for key_ref, value_ref in doc.top_dict():
        if key_ref not in keys:
            keys[key_ref] = doc.text(key_ref, MAX_KEY_BYTES)
        key = keys[key_ref]
        if key not in wanted or key in out:
            continue
        as_string = key in strings
        slot = (value_ref, as_string)
        if slot not in values:
            values[slot] = doc.text(value_ref, len(body)) if as_string else doc.data(value_ref)
        value = values[slot]
        if value is not None:
            out[key] = value
    return out
