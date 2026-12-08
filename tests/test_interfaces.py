"""The director's own LAN addresses and which one is on the receiver's subnet."""

from types import SimpleNamespace

from director.interfaces import Address, preselect, private_ipv4s


def adapter(name, *ips):
    return SimpleNamespace(nice_name=name, ips=[SimpleNamespace(ip=ip, network_prefix=prefix, is_IPv4=isinstance(ip, str))
                                                for ip, prefix in ips])


ADAPTERS = [
    adapter("lo0", ("127.0.0.1", 8), (("::1", 0, 0), 128)),
    adapter("eth0", (("fe80::1", 0, 2), 64), ("192.168.1.10", 24)),
    adapter("eth1", ("192.168.4.15", 24), (("fd00::5", 0, 0), 64)),
    adapter("wan", ("203.0.113.7", 24)),
    adapter("link", ("169.254.3.4", 16)),
    adapter("docker0", ("172.17.0.1", 16)),
]


def test_only_private_ipv4_without_loopback_public_or_link_local():
    assert private_ipv4s(ADAPTERS) == [Address("192.168.1.10", 24, "eth0"), Address("192.168.4.15", 24, "eth1"),
                                       Address("172.17.0.1", 16, "docker0")]


def test_an_address_on_two_adapters_is_listed_once():
    twice = [adapter("eth0", ("192.168.1.10", 24)), adapter("br0", ("192.168.1.10", 24))]
    assert private_ipv4s(twice) == [Address("192.168.1.10", 24, "eth0")]


def test_preselect_picks_the_address_on_the_receivers_subnet():
    addresses = private_ipv4s(ADAPTERS)
    assert preselect(addresses, "192.168.4.226") == Address("192.168.4.15", 24, "eth1")
    assert preselect(addresses, "192.168.1.50") == Address("192.168.1.10", 24, "eth0")


def test_preselect_without_a_match_is_none():
    assert preselect(private_ipv4s(ADAPTERS), "10.9.9.9") is None
    assert preselect([], "192.168.4.226") is None


def test_preselect_prefers_the_narrowest_matching_subnet():
    wide_then_narrow = [Address("192.168.2.2", 8, "eth9"), Address("192.168.4.15", 24, "eth1")]
    assert preselect(wide_then_narrow, "192.168.4.226") == Address("192.168.4.15", 24, "eth1")
