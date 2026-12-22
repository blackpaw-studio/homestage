"""Where a URL the user typed in may lead: which addresses, and which hosts may receive credentials.

Loopback, link-local (cloud metadata included), unspecified, multicast and reserved addresses are never
reachable. Plain http stays on the LAN; https may also leave it.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network, ip_address

from yarl import URL

SCHEMES = ("http", "https")

_THIS_NETWORK = IPv4Network("0.0.0.0/8")
_LAN = (
    IPv4Network("10.0.0.0/8"), IPv4Network("172.16.0.0/12"), IPv4Network("192.168.0.0/16"),
    IPv6Network("fc00::/7"),
)
_METADATA_V6 = IPv6Address("fd00:ec2::254")
_NAT64 = IPv6Network("64:ff9b::/96")

# Servers whose calendars live on sibling hosts. A ``*.`` entry is honoured over https only.
_PROVIDER_HOSTS = {"caldav.icloud.com": ("*.icloud.com",)}

Allowed = Callable[[str, str], bool]  # (ip, scheme) -> may connect


def address_allowed(ip: str, scheme: str) -> bool:
    """Whether a ``scheme`` request may connect to ``ip``."""
    try:
        address = _unwrap(ip_address(ip.partition("%")[0]))
    except ValueError:
        return False
    if scheme not in SCHEMES or _never(address):
        return False
    return scheme == "https" or any(address in network for network in _LAN)


def check_user_url(url: str, *, https_only: bool, allowed: Allowed = address_allowed) -> str | None:
    """Why ``url`` must not be requested, or None. A host name is judged again by what it resolves to;
    a literal address is judged here, because nothing resolves it. The message never repeats the URL."""
    parsed = _parse(url)
    if parsed is None or parsed.scheme not in SCHEMES:
        return "Enter a full http:// or https:// address."
    if https_only and parsed.scheme != "https":
        return "The address must start with https://."
    host = parsed.raw_host or ""
    # All digits and dots is an address even when it is not canonical (127.1, 2130706433).
    is_literal = ":" in host or host.replace(".", "").isdigit()
    if is_literal and not allowed(host, parsed.scheme):
        return "That address is not allowed."
    return None


def credential_hosts_for(server_url: str) -> frozenset[str]:
    """The hosts a password saved for ``server_url`` may be sent to: its own, plus the provider table's."""
    parsed = _parse(server_url)
    if parsed is None:
        return frozenset()
    host = _host(parsed)
    siblings = _PROVIDER_HOSTS.get(host, ()) if parsed.scheme == "https" else ()
    return frozenset((host, *siblings))


def credentials_may_reach(url: str, credential_hosts: Collection[str]) -> bool:
    """Whether credentials limited to ``credential_hosts`` may be sent to ``url``."""
    parsed = _parse(url)
    if parsed is None:
        return False
    host = _host(parsed)
    return any(
        parsed.scheme == "https" and host.endswith(entry[1:]) if entry.startswith("*.") else host == entry
        for entry in credential_hosts
    )


def _parse(url: str) -> URL | None:
    """``url`` as the HTTP client will read it, or None when it names no host."""
    if any(character.isspace() or not character.isprintable() for character in url):
        return None
    try:
        parsed = URL(url)
        return parsed if parsed.raw_host and parsed.port != 0 else None
    except ValueError:
        return None


def _host(url: URL) -> str:
    return (url.raw_host or "").lower().rstrip(".")


def _unwrap(address: IPv4Address | IPv6Address) -> IPv4Address | IPv6Address:
    """The IPv4 address an IPv6 one stands for (mapped, NAT64, 6to4), else the address itself."""
    if isinstance(address, IPv4Address):
        return address
    if address in _NAT64:
        return IPv4Address(int(address) & 0xFFFF_FFFF)
    return address.ipv4_mapped or address.sixtofour or address


def _never(address: IPv4Address | IPv6Address) -> bool:
    return (
        address.is_loopback or address.is_link_local or address.is_unspecified or address.is_multicast
        or address.is_reserved or address in _THIS_NETWORK or address == _METADATA_V6
    )
