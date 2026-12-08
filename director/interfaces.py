"""This host's private IPv4 addresses, for the wizard's Network step (where the HomeView fetches HLS)."""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from director.config import lan_bind_ip


@dataclass(frozen=True)
class Address:
    ip: str
    prefix: int
    interface: str

    @property
    def network(self) -> ipaddress.IPv4Network:
        return ipaddress.IPv4Network(f"{self.ip}/{self.prefix}", strict=False)


def _usable(ip: str) -> bool:
    try:
        lan_bind_ip(ip)
    except ValueError:
        return False
    return not ipaddress.ip_address(ip).is_loopback


def private_ipv4s(adapters: Iterable[Any]) -> list[Address]:
    """Private (RFC 1918) IPv4 addresses from ifaddr-style adapters, in adapter order, each once."""
    found: dict[str, Address] = {}
    for adapter in adapters:
        for entry in adapter.ips:
            if entry.is_IPv4 and entry.ip not in found and _usable(entry.ip):
                found[entry.ip] = Address(entry.ip, int(entry.network_prefix), str(adapter.nice_name))
    return list(found.values())


def preselect(addresses: Iterable[Address], receiver_ip: str) -> Address | None:
    """The address on the receiver's subnet (the narrowest, if several match), else None."""
    target = ipaddress.ip_address(receiver_ip)
    matches = [a for a in addresses if target in a.network]
    return max(matches, key=lambda a: a.prefix, default=None)


def host_addresses() -> list[Address]:
    import ifaddr

    return private_ipv4s(ifaddr.get_adapters())
