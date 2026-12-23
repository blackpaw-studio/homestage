"""`setup receivers scan` through the CLI, with the pyatv boundary faked."""

from __future__ import annotations

import pytest

from director.config import AirPlayServiceConfig
from director.receiver_pyatv import Found


def _found(name: str, model: str, ip: str) -> Found:
    record = AirPlayServiceConfig(identifier=f"id-{name}", port=7000, name=name, properties={"pk": "abc"})
    return Found(name, model, ip, record)


TV = _found("Apple TV", "AppleTV14,1", "192.168.1.30")
VIEW = _found("Zed", "HomeAccessory17,1", "192.168.1.31")


class FakeReceivers:
    def __init__(self, found=(), error: Exception | None = None) -> None:
        self.found, self.error, self.asked = list(found), error, []

    async def discover(self):
        self.asked.append(None)
        if self.error:
            raise self.error
        return list(self.found)

    async def scan_ip(self, ip):
        self.asked.append(ip)
        return next((f for f in self.found if f.ip == ip), None)


@pytest.fixture
def scan(setup_cli, make_deps):
    async def run(receivers: FakeReceivers, *extra: str, **boundaries):
        deps = make_deps(receivers=receivers, **{"multicast_probe": lambda: None, **boundaries})
        return await setup_cli("receivers", "scan", "--json", *extra, deps=deps)

    return run


async def test_homeviews_come_first(scan):
    run = await scan(FakeReceivers([TV, VIEW]))

    assert run.code == 0 and run.json["step"] == "receivers.scan"
    assert run.json["data"]["receivers"] == [
        {"id": "id-Zed", "name": "Zed", "model": "HomeAccessory17,1", "ip": "192.168.1.31", "homeview": True},
        {"id": "id-Apple TV", "name": "Apple TV", "model": "AppleTV14,1", "ip": "192.168.1.30",
         "homeview": False},
    ]


async def test_ip_asks_only_that_address(scan):
    receivers = FakeReceivers([TV, VIEW])

    run = await scan(receivers, "--ip", "192.168.1.30")

    assert [r["id"] for r in run.json["data"]["receivers"]] == ["id-Apple TV"]
    assert receivers.asked == ["192.168.1.30"]


async def test_nothing_found_suggests_ip(scan):
    run = await scan(FakeReceivers())

    assert run.code == 3 and run.json["error"]["code"] == "no_receivers"
    assert "--ip" in run.json["error"]["fix"]


async def test_nothing_at_the_address(scan):
    run = await scan(FakeReceivers(), "--ip", "192.168.1.30")

    assert run.code == 3 and "192.168.1.30" in run.json["error"]["message"]


@pytest.mark.parametrize("ip", ["8.8.8.8", "127.0.0.1", "homeview.local"])
async def test_only_private_addresses_are_probed(scan, ip):
    receivers = FakeReceivers()

    run = await scan(receivers, "--ip", ip)

    assert run.code == 2 and run.json["error"]["code"] == "bad_ip"
    assert receivers.asked == []


async def test_a_network_error_is_unreachable_not_a_bug(scan):
    run = await scan(FakeReceivers(error=OSError(65, "No route to host")))

    assert run.code == 3 and run.json["error"]["code"] == "scan_failed"


def _blocked() -> None:
    raise OSError(65, "No route to host")


@pytest.mark.parametrize("platform, hint", [("darwin", "Privacy & Security > Local Network"),
                                            ("linux", "firewall")])
async def test_a_blocked_multicast_send_is_not_blamed_on_the_receiver(scan, platform, hint):
    run = await scan(FakeReceivers(), multicast_probe=_blocked, platform=platform)

    assert run.code == 3 and run.json["error"]["code"] == "multicast_blocked"
    assert "could not send" in run.json["error"]["message"]
    assert hint in run.json["error"]["fix"] and "receivers scan --ip <address>" in run.json["error"]["fix"]


@pytest.mark.parametrize("found, extra", [([TV], ()), ([], ("--ip", "192.168.1.30"))])
async def test_no_probe_after_a_find_or_an_ip_scan(scan, make_deps, found, extra):
    run = await scan(FakeReceivers(found), *extra, multicast_probe=make_deps().multicast_probe)

    assert run.json["error"] is None or run.json["error"]["code"] == "no_receivers"
