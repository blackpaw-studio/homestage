"""The setup wizard's pyatv boundary: discovery, a one-address scan, and PIN pairing."""

import logging

import pytest
from pyatv import exceptions as pyatv_exc

from director.receiver_pyatv import Found, PairingFailed, PyatvReceivers
from tests.fakes import FakePyatv, FakeScanConfig

SENTINEL = "SENTINEL-SECRET-7f3a9c"
LIVING = FakeScanConfig("Living Room", "192.168.1.50", "HomeAccessory17,1", identifier="AA:BB:CC:DD:EE:01",
                        properties={"features": "0x4A7FDE55,0x3C177BDE", "acl": "0"})
KITCHEN = FakeScanConfig("Kitchen", "192.168.1.51", "HomeAccessory17,1", identifier="AA:BB:CC:DD:EE:02")
APPLE_TV = FakeScanConfig("Den", "192.168.1.40", "AppleTV14,1", identifier="AA:BB:CC:DD:EE:03")
SPEAKER = FakeScanConfig("Alpha speaker", "192.168.1.41", "AudioAccessory6,1", identifier="AA:BB:CC:DD:EE:04")


def receivers(fake: FakePyatv) -> PyatvReceivers:
    return PyatvReceivers(scan=fake.scan, pair=fake.pair, environ=fake.environ, timeout=1)


async def test_discover_lists_homeview_models_first():
    found = await receivers(FakePyatv([SPEAKER, APPLE_TV, KITCHEN, LIVING])).discover()
    assert [f.name for f in found] == ["Kitchen", "Living Room", "Alpha speaker", "Den"]
    assert [f.homeview for f in found] == [True, True, False, False]
    assert found[1].ip == "192.168.1.50" and found[1].model == "HomeAccessory17,1"


async def test_discover_skips_devices_without_an_airplay_service_or_identifier():
    no_airplay = FakeScanConfig("TV", "192.168.1.60", "AppleTV5,3", airplay=False)
    no_id = FakeScanConfig("Odd", "192.168.1.61", None, identifier=None)
    assert await receivers(FakePyatv([no_airplay, no_id, LIVING])).discover() == [
        (await receivers(FakePyatv([LIVING])).discover())[0]]


async def test_txt_properties_are_copied_into_the_airplay_service():
    [found] = await receivers(FakePyatv([LIVING])).discover()
    svc = found.airplay_service
    assert (svc.identifier, svc.port, svc.name) == ("AA:BB:CC:DD:EE:01", 7000, "Living Room")
    assert svc.properties["features"] == "0x4A7FDE55,0x3C177BDE"
    assert svc.properties["model"] == "HomeAccessory17,1"


async def test_scan_ip_asks_only_that_address():
    fake = FakePyatv([LIVING, KITCHEN])
    found = await receivers(fake).scan_ip("192.168.1.51")
    assert isinstance(found, Found) and found.name == "Kitchen"
    assert fake.scans[-1]["hosts"] == ["192.168.1.51"]
    assert await receivers(fake).scan_ip("192.168.1.99") is None


async def _paired(fake: FakePyatv, pin: str, client_name: str = "HomeStage"):
    [found] = await receivers(fake).discover()
    handle = await receivers(fake).open_pairing(found, client_name)
    await handle.begin()
    return handle, await handle.finish(pin)


async def test_pairing_returns_the_credentials_and_sets_the_env_name_before_begin():
    fake = FakePyatv([LIVING], credentials=SENTINEL)
    handle, creds = await _paired(fake, "1234", "HomeStage (test)")
    assert creds.reveal() == SENTINEL
    handler = fake.handlers[0]
    assert handler.env_name_at_begin == "HomeStage (test)" and handler.name == "HomeStage (test)"
    assert handler.pin_code == "1234"
    await handle.close()
    assert handler.closed


async def test_the_pairing_config_carries_the_scanned_service():
    fake = FakePyatv([LIVING])
    await _paired(fake, "1234")
    config = fake.handlers[0].config
    assert str(config.address) == "192.168.1.50" and config.identifier == "AA:BB:CC:DD:EE:01"


async def test_a_wrong_pin_is_pin_mismatch_without_pyatv_text():
    fake = FakePyatv([LIVING])
    with pytest.raises(PairingFailed) as err:
        await _paired(fake, "9999")
    assert err.value.kind == "pin_mismatch" and "M4" not in str(err.value)


@pytest.mark.parametrize("exc,kind", [
    (pyatv_exc.ConnectionFailedError("no route"), "unreachable"),
    (OSError("refused"), "unreachable"),
    (pyatv_exc.BackOffError("wait"), "refused"),
    (pyatv_exc.PairingError("start failed"), "refused"),
])
async def test_begin_failures_map_to_codes(exc, kind):
    fake = FakePyatv([LIVING])
    fake.begin_error = exc
    [found] = await receivers(fake).discover()
    handle = await receivers(fake).open_pairing(found, "HomeStage")
    with pytest.raises(PairingFailed) as err:
        await handle.begin()
    assert err.value.kind == kind


async def test_beginning_again_opens_a_fresh_pairing_and_closes_the_old_one():
    fake = FakePyatv([LIVING])
    [found] = await receivers(fake).discover()
    handle = await receivers(fake).open_pairing(found, "HomeStage")
    await handle.begin()
    await handle.begin()
    assert len(fake.handlers) == 2 and fake.handlers[0].closed and not fake.handlers[1].closed
    assert (await handle.finish("1234")).reveal() == "FAKE-CREDS"


@pytest.mark.parametrize("pin", ["123", "12345", "abcd", "12 4", "١٢٣٤"])
async def test_finish_rejects_anything_but_four_ascii_digits(pin):
    fake = FakePyatv([LIVING])
    [found] = await receivers(fake).discover()
    handle = await receivers(fake).open_pairing(found, "HomeStage")
    await handle.begin()
    with pytest.raises(ValueError):
        await handle.finish(pin)


async def test_credentials_never_appear_in_repr_or_logs(caplog):
    fake = FakePyatv([LIVING], credentials=SENTINEL)
    with caplog.at_level(logging.DEBUG):
        handle, creds = await _paired(fake, "1234")
    assert SENTINEL not in repr(creds) and SENTINEL not in repr(handle)
    assert SENTINEL not in caplog.text


# ---- /info fallback across subnets -----------------------

import asyncio  # noqa: E402
import plistlib  # noqa: E402

from director.airplay_info import AirPlayInfo, MAX_INFO_BYTES, USER_AGENT, parse_txt  # noqa: E402

TXT_KEYS = ["acl", "at", "btaddr", "c", "deviceid", "features", "fex", "flags", "gcgl", "gid", "igl", "model",
            "osvers", "pi", "pk", "protovers", "psi", "srcvers", "vv"]


def txt(entries: list[bytes]) -> bytes:
    return b"".join(bytes([len(e)]) + e for e in entries)


def info_plist(**over) -> bytes:
    """A made-up receiver's /info: placeholder ids, the same 19 TXT keys as a HomeView."""
    values = {k: f"v-{k}" for k in TXT_KEYS} | {"deviceid": "00:11:22:33:44:55", "model": "HomeAccessory17,1"}
    body = {"deviceID": "00:11:22:33:44:55", "name": "Test Room", "model": "HomeAccessory17,1",
            "txtAirPlay": txt([f"{k}={v}".encode() for k, v in values.items()])} | over
    return plistlib.dumps(body, fmt=plistlib.FMT_BINARY)


class FakeResponse:
    def __init__(self, status: int, body: bytes, declared: int | None) -> None:
        self.status, self._body = status, body
        self.content_length = len(body) if declared is None else declared
        self.content = self

    async def iter_chunked(self, size: int):
        for i in range(0, len(self._body), size):
            yield self._body[i:i + size]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeHttp:
    """The injected HTTP client: records each GET and answers with a scripted response."""

    def __init__(self, status: int = 200, body: bytes = b"", declared: int | None = None,
                 error: BaseException | None = None) -> None:
        self.status, self.body, self.declared, self.error = status, body, declared, error
        self.requests: list[tuple[str, dict]] = []

    def get(self, url: str, **kwargs):
        self.requests.append((url, kwargs))
        if self.error is not None:
            raise self.error
        return FakeResponse(self.status, self.body, self.declared)


def with_info(fake: FakePyatv, http: FakeHttp) -> PyatvReceivers:
    return PyatvReceivers(scan=fake.scan, pair=fake.pair, environ=fake.environ, timeout=1, info=AirPlayInfo(http).fetch)


async def test_an_mdns_miss_falls_back_to_info_and_builds_the_same_record():
    http = FakeHttp(body=info_plist())
    found = await with_info(FakePyatv([]), http).scan_ip("192.168.2.20")
    assert (found.name, found.model, found.ip, found.homeview) == ("Test Room", "HomeAccessory17,1", "192.168.2.20", True)
    svc = found.airplay_service
    assert (svc.identifier, svc.port, svc.name) == ("00:11:22:33:44:55", 7000, "Test Room")
    assert sorted(svc.properties) == TXT_KEYS and svc.properties["features"] == "v-features"
    [(url, kwargs)] = http.requests
    assert url == "http://192.168.2.20:7000/info"
    assert kwargs["headers"]["User-Agent"] == USER_AGENT == "AirPlay/550.10"
    assert kwargs["timeout"].total == 5 and kwargs["allow_redirects"] is False


async def test_an_mdns_answer_never_calls_info():
    http = FakeHttp(body=info_plist())
    found = await with_info(FakePyatv([LIVING]), http).scan_ip("192.168.1.50")
    assert found.name == "Living Room" and http.requests == []


@pytest.mark.parametrize("http", [
    FakeHttp(status=403, body=info_plist()),
    FakeHttp(error=asyncio.TimeoutError()),
    FakeHttp(error=OSError("connection refused")),
    FakeHttp(body=b"x" * (MAX_INFO_BYTES + 1)),
    FakeHttp(body=b"x" * (MAX_INFO_BYTES + 1), declared=10),  # a lying Content-Length
    FakeHttp(body=info_plist(), declared=MAX_INFO_BYTES + 1),
    FakeHttp(body=b"not a plist"),
    FakeHttp(body=plistlib.dumps(["a", "list"], fmt=plistlib.FMT_BINARY)),
    FakeHttp(body=info_plist(deviceID="")),
    FakeHttp(body=info_plist(name=7)),
    FakeHttp(body=info_plist(txtAirPlay="not bytes")),
], ids=["403", "timeout", "refused", "oversize", "oversize-lying-length", "declared-oversize", "garbage",
        "not-a-dict", "no-id", "bad-name", "bad-txt"])
async def test_info_failures_are_not_found(http, caplog):
    with caplog.at_level(logging.DEBUG):
        assert await with_info(FakePyatv([]), http).scan_ip("192.168.2.20") is None
    assert "v-pk" not in caplog.text  # the body is never logged


@pytest.mark.parametrize("ip", ["8.8.8.8", "127.0.0.1", "169.254.1.1", "fd00::1", "nonsense"])
async def test_info_is_only_fetched_from_private_ipv4(ip):
    http = FakeHttp(body=info_plist())
    assert await AirPlayInfo(http).fetch(ip) is None and http.requests == []


def test_txt_parsing_skips_malformed_entries():
    raw = txt([b"model=HomeAccessory17,1", b"novalue", b"=empty-key", b"\xff\xfe=bad-utf8", b"pk=abc=def", b"flags="])
    raw += bytes([40]) + b"truncated"  # a length running past the end
    assert parse_txt(raw) == {"model": "HomeAccessory17,1", "pk": "abc=def", "flags": ""}


# ---- untrusted plist bounds: a 64 KB body must not decode into hundreds of MB ------------

import struct  # noqa: E402
import tracemalloc  # noqa: E402

from director.airplay_info import MAX_PLIST_OBJECTS, found_from_info  # noqa: E402

DECODE_BUDGET = 1_000_000  # bytes: far above a real /info (~2 KB), far below what aliasing reaches


def _count(marker: int, n: int) -> bytes:
    return bytes([marker | n]) if n < 15 else bytes([marker | 0xF, 0x11]) + n.to_bytes(2, "big")


def _ascii(s: bytes) -> bytes:
    return _count(0x50, len(s)) + s


def _refs(marker: int, refs: list[int]) -> bytes:
    return _count(marker, len(refs)) + b"".join(r.to_bytes(2, "big") for r in refs)


def aliased_plist(aliases: int, string_size: int = 30_000) -> bytes:
    """A valid /info plus a "junk" array whose `aliases` object refs all point at one big string's
    offset: distinct refs, so plistlib decodes the string once per ref (aliases x string_size)."""
    fields = [(b"deviceID", _ascii(b"00:11:22:33:44:55")), (b"name", _ascii(b"Test Room")),
              (b"model", _ascii(b"HomeAccessory17,1")), (b"txtAirPlay", _count(0x40, 7) + b"\x06pk=abc")]
    n_keys = len(fields) + 1
    key_refs = list(range(1, n_keys + 1))
    val_refs = list(range(n_keys + 1, 2 * n_keys + 1))
    junk = 2 * n_keys  # the array's index; the aliases follow it
    objects = [_count(0xD0, n_keys) + b"".join(r.to_bytes(2, "big") for r in key_refs + val_refs)]
    objects += [_ascii(k) for k, _ in fields] + [_ascii(b"junk")]
    objects += [v for _, v in fields] + [_refs(0xA0, list(range(junk + 1, junk + 1 + aliases)))]
    out, offsets = bytearray(b"bplist00"), []
    for obj in objects:
        offsets.append(len(out))
        out += obj
    big = len(out)
    out += _ascii(b"A" * string_size)
    offsets += [big] * aliases
    table = len(out)
    out += b"".join(o.to_bytes(4, "big") for o in offsets)
    out += bytes(6) + bytes([4, 2]) + struct.pack(">QQQ", len(offsets), 0, table)
    return bytes(out)


def _peak(fn):
    tracemalloc.start()
    try:
        result = fn()
        return result, tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_an_aliasing_plist_over_the_object_cap_is_refused_without_decoding_it():
    body = aliased_plist(1_000)
    assert len(body) < MAX_INFO_BYTES and MAX_PLIST_OBJECTS == 512
    found, peak = _peak(lambda: found_from_info("192.168.2.20", body))
    assert found is None and peak < DECODE_BUDGET


def test_aliasing_under_the_object_cap_only_reads_the_four_fields():
    body = aliased_plist(400)
    found, peak = _peak(lambda: found_from_info("192.168.2.20", body))
    assert found.name == "Test Room" and found.airplay_service.properties == {"pk": "abc"}
    assert peak < DECODE_BUDGET


def test_a_unicode_name_reads_the_same_as_plistlib():
    found = found_from_info("192.168.2.20", info_plist(name="Den Room"))
    assert found.name == "Den Room"


@pytest.mark.parametrize("body", [
    b"bplist00" + bytes(40),                                     # zero objects
    info_plist()[:-32] + bytes(6) + bytes([1, 1]) + struct.pack(">QQQ", 3, 9, 10),  # top past the count
    info_plist()[:-8] + struct.pack(">Q", 10**9),                # offset table past the end
    b"bplist00" + b"\x50" + bytes(6) + bytes([1, 1]) + struct.pack(">QQQ", 1, 0, 9),  # table overlaps trailer
])
def test_malformed_trailers_are_not_found(body):
    assert found_from_info("192.168.2.20", body) is None


def test_other_top_level_values_of_any_type_are_ignored():
    extras = {"displays": [{"width": 1920, "height": 1080, "uuid": "x"}], "features": 2**62, "pi": "x",
              "keepAliveLowPower": True, "initialVolume": -20.0, "statusFlags": 4}
    found = found_from_info("192.168.2.20", info_plist(**extras))
    assert found.name == "Test Room" and len(found.airplay_service.properties) == 19


# ---- untrusted plist bounds: CPU, not just memory ----------------------------------------

import director.bplist_fields as bplist_fields  # noqa: E402


def duplicate_key_plist(entries: int, value_chars: int = 16_000) -> bytes:
    """A top dict of `entries` duplicate "name" keys, all pointing at one invalid UTF-16 value
    (lone surrogates), so a reader that retries failed decodes redoes the work per entry."""
    objects = [_count(0xD0, entries) + bytes([1] * entries + [2] * entries),  # 1-byte refs
               _ascii(b"name"),
               _count(0x60, value_chars) + b"\xd8\x00" * value_chars]
    out, offsets = bytearray(b"bplist00"), []
    for obj in objects:
        offsets.append(len(out))
        out += obj
    table = len(out)
    out += b"".join(o.to_bytes(4, "big") for o in offsets)
    out += bytes(6) + bytes([4, 1]) + struct.pack(">QQQ", len(offsets), 0, table)
    return bytes(out)


@pytest.fixture
def bytes_read(monkeypatch):
    """Total payload bytes the reader slices out: the work it does on the body."""
    total = {"n": 0}
    original = bplist_fields._Doc._bytes

    def counting(self, start, size):
        total["n"] += max(size, 0)
        return original(self, start, size)

    monkeypatch.setattr(bplist_fields._Doc, "_bytes", counting)
    return total


def test_more_dict_entries_than_the_object_cap_are_refused(bytes_read):
    body = duplicate_key_plist(16_000)
    assert len(body) <= MAX_INFO_BYTES
    assert found_from_info("192.168.2.20", body) is None
    assert bytes_read["n"] <= 2 * len(body)


def test_a_value_ref_that_failed_to_decode_is_not_decoded_again(bytes_read):
    body = duplicate_key_plist(MAX_PLIST_OBJECTS)
    assert found_from_info("192.168.2.20", body) is None
    assert bytes_read["n"] <= 2 * len(body)


def test_fields_sharing_one_deduplicated_value_all_read():
    """bplist writers store equal strings once, so name and model can be the same ref."""
    body = info_plist(name="HomeAccessory17,1", model="HomeAccessory17,1", deviceID="HomeAccessory17,1")
    found = found_from_info("192.168.2.20", body)
    assert (found.name, found.model, found.airplay_service.identifier) == ("HomeAccessory17,1",) * 3
