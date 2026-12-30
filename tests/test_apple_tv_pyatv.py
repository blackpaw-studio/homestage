"""The Apple TV pyatv boundary: discovery, pairing either protocol, connecting, and what's playing."""

from __future__ import annotations

import logging
import os

import pytest
from pyatv import exceptions as pyatv_exc
from pyatv.const import Protocol

from director.apple_tv_pyatv import NeedsRepair, PyatvAppleTvs, Refused, Sample, Unreachable
from director.apple_tv_store import AppleTv, AppleTvCreds
from director.config import Credentials
from tests.fakes import FakeAtvConfig, FakePlaying, FakePyatv, FakeScanConfig

SENTINEL_AIR = "SENTINEL-AIR-41c9"
SENTINEL_COMP = "SENTINEL-COMP-9d02"
LIVING = FakeAtvConfig("Living Room", "192.0.2.40", identifier="ATV-LIVING")
BEDROOM = FakeAtvConfig("Bedroom", "192.0.2.41", identifier="ATV-BEDROOM", companion=False)
HOMEPOD = FakeAtvConfig("Kitchen", "192.0.2.42", identifier="POD", os="audioos")
MAC = FakeAtvConfig("Studio", "192.0.2.43", identifier="MAC", os="macos")
RECEIVER = FakeScanConfig("HomeView", "192.0.2.226", "HomeAccessory17,1")


def boundary(fake: FakePyatv) -> PyatvAppleTvs:
    return PyatvAppleTvs(scan=fake.scan, pair=fake.pair, connect=fake.connect, environ=fake.environ, timeout=1)


def library_entry(companion: bool = True) -> AppleTv:
    return AppleTv.model_validate({"id": "living-room", "name": "Living Room", "model": "Apple TV 4K",
                                   "identifiers": ["ATV-LIVING", "ATV-LIVING-MRP"], "address": "192.0.2.40",
                                   "paired": {"airplay": True, "companion": companion}})


def creds(companion: bool = True) -> AppleTvCreds:
    return AppleTvCreds(Credentials(SENTINEL_AIR), Credentials(SENTINEL_COMP) if companion else None)


async def test_discover_keeps_only_tvos_devices_with_their_identifiers():
    found = await boundary(FakePyatv([HOMEPOD, BEDROOM, MAC, LIVING])).discover()
    assert [f.name for f in found] == ["Bedroom", "Living Room"]
    living = found[1]
    assert (living.id, living.ip, living.model) == ("ATV-LIVING", "192.0.2.40", "Apple TV 4K (gen 2)")
    assert living.identifiers == ("ATV-LIVING", "ATV-LIVING-MRP") and living.companion
    assert not found[0].companion


async def test_scan_ip_asks_only_that_address_and_ignores_receivers():
    fake = FakePyatv([LIVING, BEDROOM, RECEIVER])
    found = await boundary(fake).scan_ip("192.0.2.40")
    assert found.name == "Living Room" and fake.scans[-1]["hosts"] == ["192.0.2.40"]
    assert await boundary(fake).scan_ip("192.0.2.226") is None
    assert await boundary(fake).scan_ip("192.0.2.99") is None


@pytest.mark.parametrize("protocol", [Protocol.AirPlay, Protocol.Companion])
async def test_pairing_rescans_the_address_and_pairs_that_protocol(protocol):
    fake = FakePyatv([LIVING], credentials=SENTINEL_AIR)
    handle = await boundary(fake).open_pairing("192.0.2.40", ("ATV-LIVING",), protocol)
    await handle.begin()
    assert fake.scans[-1]["hosts"] == ["192.0.2.40"] and fake.handlers[-1].protocol == protocol
    assert fake.handlers[-1].config.identifier == "ATV-LIVING"
    assert (await handle.finish("1234")).reveal() == SENTINEL_AIR


async def test_pairing_uses_the_receivers_pairing_name_and_never_writes_it():
    environ = {"AIRPLAY_CLIENT_NAME": "Den Director"}
    fake = FakePyatv([LIVING], environ=environ)
    before = dict(os.environ)
    handle = await boundary(fake).open_pairing("192.0.2.40", ("ATV-LIVING",), Protocol.Companion)
    await handle.begin()
    await handle.finish("1234")
    await boundary(fake).connect(library_entry(), creds())
    assert fake.handlers[-1].name == "Den Director"
    assert environ == {"AIRPLAY_CLIENT_NAME": "Den Director"} and dict(os.environ) == before


async def test_pairing_a_device_that_is_gone_is_unreachable():
    with pytest.raises(Unreachable):
        await boundary(FakePyatv([])).open_pairing("192.0.2.40", ("ATV-LIVING",), Protocol.AirPlay)


async def test_connect_rescans_by_unicast_and_sets_both_credentials():
    fake = FakePyatv([LIVING])
    await boundary(fake).connect(library_entry(), creds())
    scan = fake.scans[-1]
    assert scan["hosts"] == ["192.0.2.40"] and set(scan["identifier"]) == {"ATV-LIVING", "ATV-LIVING-MRP"}
    assert fake.connects[-1]["credentials"] == {Protocol.AirPlay: SENTINEL_AIR, Protocol.Companion: SENTINEL_COMP}


async def test_companion_credentials_are_omitted_when_not_paired():
    fake = FakePyatv([LIVING])
    await boundary(fake).connect(library_entry(companion=False), creds(companion=False))
    assert fake.connects[-1]["credentials"] == {Protocol.AirPlay: SENTINEL_AIR}


@pytest.mark.parametrize(
    ("exc", "kind"),
    [
        (pyatv_exc.AuthenticationError("bad proof " + SENTINEL_AIR), NeedsRepair),
        (pyatv_exc.InvalidCredentialsError("nope"), NeedsRepair),
        (pyatv_exc.ConnectionFailedError("no route"), Unreachable),
        (OSError(113, "No route to host"), Unreachable),
        (TimeoutError(), Unreachable),
        (pyatv_exc.ProtocolError("weird " + SENTINEL_AIR), Refused),
        (RuntimeError("boom"), Refused),
    ],
)
async def test_connect_errors_map_to_kinds_without_pyatv_text(exc, kind, caplog):
    fake = FakePyatv([LIVING])
    fake.connect_script = [exc]
    with caplog.at_level(logging.DEBUG), pytest.raises(kind) as err:
        await boundary(fake).connect(library_entry(), creds())
    assert SENTINEL_AIR not in str(err.value) + caplog.text


async def test_connect_to_a_device_missing_from_the_scan_is_unreachable():
    with pytest.raises(Unreachable):
        await boundary(FakePyatv([])).connect(library_entry(), creds())


TV = FakePlaying("Playing", title="Woe’s Hollow", series="Severance", season=2, episode=4, position=1394,
                 total_time=2462, hash="art-1")


async def test_poll_reads_what_is_playing_and_the_app():
    fake = FakePyatv([LIVING])
    fake.playing, fake.app = TV, ("com.apple.TVWatchList", "TV")
    link = await boundary(fake).connect(library_entry(), creds())
    sample = await link.poll()
    assert sample == Sample(play_state="playing", app_id="com.apple.TVWatchList", app_name="TV",
                            title="Woe’s Hollow", artist=None, album=None, series="Severance", season=2, episode=4,
                            position=1394.0, duration=2462.0, artwork_id="art-1")


@pytest.mark.parametrize(("media_type", "expected"), [("Video", "video"), ("TV", "tv"), ("Music", "music"),
                                                      ("Unknown", None)])
async def test_poll_reads_the_media_type(media_type: str, expected: str | None):
    fake = FakePyatv([LIVING])
    fake.playing, fake.app = FakePlaying("Playing", title="Cardassians", media_type=media_type), None
    link = await boundary(fake).connect(library_entry(), creds())
    assert (await link.poll()).media_type == expected


async def test_push_updates_arrive_as_samples_and_a_lost_link_is_reported_once():
    fake = FakePyatv([LIVING])
    link = await boundary(fake).connect(library_entry(), creds())
    samples, lost = [], []
    link.start(samples.append, lost.append)
    assert fake.link.push_updater.started == 1
    fake.link.push(FakePlaying("Paused", title="Glass Horizon", artist="The Quiet Hours", position=102,
                               total_time=231))
    assert samples[-1].play_state == "paused" and samples[-1].artist == "The Quiet Hours"
    fake.link.lose(ConnectionResetError("reset " + SENTINEL_AIR))
    assert len(lost) == 1 and isinstance(lost[0], Unreachable) and SENTINEL_AIR not in str(lost[0])
    link.close()
    assert fake.link.closed and len(lost) == 1  # our own close is not a lost link


async def test_a_link_that_dropped_while_connecting_is_reported_lost():
    fake = FakePyatv([LIVING])
    link = await boundary(fake).connect(library_entry(), creds())

    def blocked(initial_delay: int = 0) -> None:
        raise pyatv_exc.BlockedStateError("push_updater is blocked")

    fake.link.push_updater.start = blocked  # what pyatv does once it has closed itself
    lost = []
    link.start(lambda _sample: None, lost.append)
    assert [e.kind for e in lost] == ["refused"]
    link.close()
    assert len(lost) == 1


async def test_artwork_and_app_list_come_back_as_plain_values():
    fake = FakePyatv([LIVING])
    fake.artwork_bytes = b"\x89PNG..."
    link = await boundary(fake).connect(library_entry(), creds())
    assert await link.artwork() == b"\x89PNG..."
    assert await link.app_list() == [("com.apple.TVWatchList", "TV"), ("com.netflix.Netflix", "Netflix")]
    fake.artwork_bytes = None
    assert await link.artwork() is None


async def test_poll_errors_map_to_kinds():
    fake = FakePyatv([LIVING])
    link = await boundary(fake).connect(library_entry(), creds())
    fake.poll_error = pyatv_exc.ConnectionLostError("gone")
    with pytest.raises(Unreachable):
        await link.poll()


async def test_pairing_falls_back_to_multicast_when_unicast_finds_nothing(caplog):
    fake = FakePyatv([LIVING], credentials=SENTINEL_AIR, unicast_blind=True)
    with caplog.at_level(logging.INFO):
        handle = await boundary(fake).open_pairing("192.0.2.40", ("ATV-LIVING",), Protocol.AirPlay)
    await handle.begin()
    assert fake.scans[-1]["hosts"] is None and fake.handlers[-1].config.identifier == "ATV-LIVING"
    assert any("multicast" in r.message and r.levelno == logging.INFO for r in caplog.records)
    assert SENTINEL_AIR not in caplog.text


async def test_connect_falls_back_to_multicast_by_identifier():
    fake = FakePyatv([LIVING, BEDROOM], unicast_blind=True)
    link = await boundary(fake).connect(library_entry(), creds())
    assert link is not None and fake.connects[-1]["config"].identifier == "ATV-LIVING"


@pytest.mark.parametrize("identifier", ["ATV-LIVING", "ATV-LIVING-MRP"])
async def test_the_multicast_fallback_filters_the_devices_itself_by_any_identifier(identifier):
    fake = FakePyatv([BEDROOM, LIVING], unicast_blind=True)
    device = library_entry().model_copy(update={"identifiers": (identifier,)})
    await boundary(fake).connect(device, creds())
    assert fake.scans[-1]["hosts"] is None and fake.scans[-1]["identifier"] is None
    assert fake.connects[-1]["config"].name == "Living Room"
    assert fake.connects[-1]["config"].get_service(Protocol.AirPlay) is not None


async def test_the_multicast_fallback_does_not_return_another_apple_tv():
    fake = FakePyatv([BEDROOM], unicast_blind=True)
    with pytest.raises(Unreachable):
        await boundary(fake).connect(library_entry(), creds())
    assert not fake.connects


@pytest.mark.parametrize("services", [("raop",), ("companion",), ("companion", "raop")])
async def test_a_record_without_airplay_is_unreachable_and_never_connected(services, caplog):
    fake = FakePyatv([LIVING.with_services(*services)])
    with caplog.at_level(logging.INFO), pytest.raises(Unreachable):
        await boundary(fake).connect(library_entry(), creds())
    assert not fake.connects and not fake.links
    found = ", ".join(sorted({"raop": "RAOP", "companion": "Companion"}[s] for s in services))
    assert f"found: {found}" in caplog.text and SENTINEL_AIR not in caplog.text


async def test_a_link_whose_metadata_is_not_mrp_is_closed_and_unreachable(caplog):
    fake = FakePyatv([LIVING.with_services("airplay", "companion", "raop", tunnel=False)])
    with caplog.at_level(logging.INFO), pytest.raises(Unreachable):
        await boundary(fake).connect(library_entry(), creds())
    assert fake.link.closed
    assert "found: AirPlay, Companion, RAOP" in caplog.text and SENTINEL_AIR not in caplog.text


async def test_a_link_that_closed_itself_before_it_could_be_checked_is_unreachable():
    fake = FakePyatv([LIVING])
    real = fake.connect

    async def connect(config, loop, **kwargs):
        atv = await real(config, loop, **kwargs)
        del atv.metadata  # stands in for pyatv's BlockedStateError on a closed device
        return atv

    with pytest.raises(Unreachable):
        await PyatvAppleTvs(scan=fake.scan, connect=connect, environ={}, timeout=1).connect(library_entry(), creds())
    assert fake.link.closed


async def test_a_record_without_companion_still_connects_and_says_so(caplog):
    fake = FakePyatv([LIVING.with_services("airplay", "raop")])
    fake.playing = TV
    with caplog.at_level(logging.INFO):
        link = await boundary(fake).connect(library_entry(), creds())
    assert (await link.poll()).play_state == "playing"
    assert "found: AirPlay, RAOP" in caplog.text


async def test_the_gate_reads_the_real_pyatv_facade_and_refuses_a_raop_only_metadata():
    """Real pyatv.connect on a record whose AirPlay service offers no remote control tunnel: it
    "connects" without any socket and RAOP serves the metadata. Nothing touches the network."""
    from ipaddress import IPv4Address

    import pyatv
    from pyatv import conf
    from pyatv.const import OperatingSystem
    from pyatv.interface import DeviceInfo

    tvos = DeviceInfo({DeviceInfo.OPERATING_SYSTEM: OperatingSystem.TvOS})
    config = conf.AppleTV(IPv4Address("192.0.2.40"), "Living Room", device_info=tvos)
    # no model or features in the properties: pyatv sets up no MRP tunnel
    config.add_service(conf.ManualService("ATV-LIVING", Protocol.AirPlay, 7000, {}))
    config.add_service(conf.ManualService("ATV-LIVING-MRP", Protocol.RAOP, 7000, {}))
    connected = []

    async def scan(loop, **kwargs):
        return [config]

    async def connect(cfg, loop):
        atv = await pyatv.connect(cfg, loop)
        connected.append(atv)
        return atv

    credentials = AppleTvCreds(Credentials("aa:bb:cc:dd"), None)
    real = PyatvAppleTvs(scan=scan, connect=connect, environ={}, timeout=1)
    with pytest.raises(Unreachable):
        await real.connect(library_entry(companion=False), credentials)
    (atv,) = connected
    with pytest.raises(pyatv_exc.BlockedStateError):
        atv.metadata  # noqa: B018 - closed


async def test_scan_ip_falls_back_to_multicast_filtered_by_address():
    fake = FakePyatv([LIVING, BEDROOM], unicast_blind=True)
    found = await boundary(fake).scan_ip("192.0.2.40")
    assert found.name == "Living Room"
    assert await boundary(fake).scan_ip("192.0.2.99") is None


async def test_unreachable_when_unicast_and_multicast_both_find_nothing(caplog):
    fake = FakePyatv([], unicast_blind=True)
    with caplog.at_level(logging.WARNING), pytest.raises(Unreachable):
        await boundary(fake).open_pairing("192.0.2.40", ("ATV-LIVING",), Protocol.AirPlay)
    assert any("192.0.2.40" in r.message and r.levelno == logging.WARNING for r in caplog.records)


async def test_the_gate_accepts_a_real_pyatv_metadata_facade_serving_mrp():
    """Guards the one thing the gate asks pyatv: were it renamed, every connect would be refused."""
    from pyatv.core.facade import FacadeMetadata

    fake = FakePyatv([LIVING])
    facade = FacadeMetadata()
    facade.register(object(), Protocol.MRP)
    facade.register(object(), Protocol.RAOP)

    async def connect(config, loop, **kwargs):
        atv = await fake.connect(config, loop, **kwargs)
        atv.metadata = facade
        return atv

    await PyatvAppleTvs(scan=fake.scan, connect=connect, environ={}, timeout=1).connect(library_entry(), creds())
    assert not fake.link.closed


@pytest.mark.parametrize("services", [("raop",), ("companion", "raop")])
async def test_connecting_goes_on_to_multicast_when_the_unicast_record_has_no_airplay(services):
    fake = FakePyatv([LIVING])
    fake.unicast_devices = [LIVING.with_services(*services)]
    await boundary(fake).connect(library_entry(), creds())
    assert [s["hosts"] for s in fake.scans] == [["192.0.2.40"], None]
    assert fake.connects[-1]["config"].get_service(Protocol.AirPlay) is not None


async def test_a_partial_unicast_record_is_still_reported_when_multicast_finds_nothing(caplog):
    fake = FakePyatv([])
    fake.unicast_devices = [LIVING.with_services("raop")]
    with caplog.at_level(logging.INFO), pytest.raises(Unreachable):
        await boundary(fake).connect(library_entry(), creds())
    assert "found: RAOP" in caplog.text


@pytest.mark.parametrize("services", [("raop",), ("companion",)])
async def test_pairing_and_setup_still_take_a_unicast_record_without_airplay(services):
    fake = FakePyatv([])
    fake.unicast_devices = [LIVING.with_services(*services)]
    assert (await boundary(fake).scan_ip("192.0.2.40")).name == "Living Room"
    await boundary(fake).open_pairing("192.0.2.40", ("ATV-LIVING",), Protocol.Companion)
    assert [s["hosts"] for s in fake.scans] == [["192.0.2.40"]] * 2


ELSEWHERE = FakeAtvConfig("Living Room", "192.0.2.50", identifier="ATV-LIVING")  # the same one, again


@pytest.mark.parametrize(
    ("answers", "expected"),
    [
        ([LIVING.with_services("raop"), ELSEWHERE], "192.0.2.50"),  # AirPlay before the stored address
        ([ELSEWHERE, LIVING], "192.0.2.40"),  # then the stored address
        ([ELSEWHERE.with_services("raop"), LIVING], "192.0.2.40"),
    ],
)
async def test_connecting_picks_the_best_of_two_records_for_one_apple_tv(answers, expected):
    fake = FakePyatv(answers)
    fake.unicast_devices = []
    await boundary(fake).connect(library_entry(), creds())
    assert str(fake.connects[-1]["config"].address) == expected
