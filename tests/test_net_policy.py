"""Which addresses and URLs a user-supplied calendar link may reach, and where credentials may go."""

import pytest

from director.net_policy import address_allowed, check_user_url, credential_hosts_for, credentials_may_reach

ICLOUD = "https://caldav.icloud.com"


@pytest.mark.parametrize("ip", [
    "127.0.0.1", "127.9.9.9", "::1",                        # loopback
    "169.254.169.254", "169.254.1.1", "fe80::1", "fe80::1%en0",  # link-local and cloud metadata
    "fd00:ec2::254", "fd00:ec2::254%1",                     # AWS metadata over IPv6
    "0.0.0.0", "0.1.2.3", "::",                             # unspecified / "this network"
    "224.0.0.1", "ff02::1",                                 # multicast
    "240.0.0.1", "255.255.255.255",                         # reserved
    "::ffff:127.0.0.1", "::ffff:169.254.169.254",           # IPv4-mapped
    "64:ff9b::7f00:1", "64:ff9b::a9fe:a9fe",                # NAT64
    "2002:7f00:1::", "2002:a9fe:a9fe::1",                   # 6to4
    "::127.0.0.1", "not-an-ip", "",
])
def test_addresses_that_are_never_reachable(ip):
    assert not address_allowed(ip, "https")
    assert not address_allowed(ip, "http")


@pytest.mark.parametrize("ip", [
    "10.0.0.5", "172.16.0.1", "172.31.255.254", "192.168.1.9", "fd12:3456::1", "::ffff:192.168.1.9",
])
def test_lan_addresses_are_reachable_either_way(ip):
    assert address_allowed(ip, "https")
    assert address_allowed(ip, "http")


@pytest.mark.parametrize("ip", [
    "93.184.216.34", "172.32.0.1", "100.64.0.1", "2606:4700::1111", "::ffff:93.184.216.34",
])
def test_addresses_outside_the_lan_need_https(ip):
    assert address_allowed(ip, "https")
    assert not address_allowed(ip, "http")


def test_other_schemes_reach_nothing():
    assert not address_allowed("192.168.1.9", "ftp")


@pytest.mark.parametrize("url", [
    "https://calendar.google.com/calendar/ical/x/private-abc/basic.ics",
    "http://192.168.1.9:8080/cal.ics",
    "http://nas.local/cal.ics",  # a name is judged when it resolves
    "https://user:pw@dav.example.com/cal.ics",
    "https://[fd12:3456::1]/cal.ics",
])
def test_urls_that_may_be_tried(url):
    assert check_user_url(url, https_only=False) is None


@pytest.mark.parametrize("url", [
    "", "cal.ics", "ftp://example.com/cal.ics", "webcal://example.com/cal.ics", "file:///etc/passwd",
    "https://", "https:///cal.ics", "https://example.com:99999/", "https://exa mple.com/", " https://example.com/",
    "https://example.com/\r\nX: 1",
    "https://127.0.0.1/", "https://[::1]/", "https://[::ffff:127.0.0.1]/", "https://169.254.169.254/latest",
    "https://2130706433/", "https://127.1/", "https://127.0.0.1./", "https://010.0.0.1/",
    "https://１２７.0.0.1/",  # full-width digits normalise to a loopback literal
    "http://93.184.216.34/cal.ics",
])
def test_urls_that_are_refused(url):
    assert check_user_url(url, https_only=False) is not None


def test_https_only_refuses_http_even_on_the_lan():
    assert check_user_url("http://192.168.1.9/dav", https_only=True) is not None
    assert check_user_url("https://192.168.1.9/dav", https_only=True) is None


def test_a_refusal_never_repeats_the_url():
    message = check_user_url("https://127.0.0.1/private-SENTINEL", https_only=False)
    assert message and "SENTINEL" not in message and "127.0.0.1" not in message


@pytest.mark.parametrize("url,allowed", [
    ("https://caldav.icloud.com/x", True),
    ("https://p42-caldav.icloud.com:443/x", True),
    ("https://P42-CalDAV.iCloud.com./x", True),
    ("http://p42-caldav.icloud.com/x", False),
    ("https://icloud.com.evil.example/x", False),
    ("https://evilicloud.com/x", False),
    ("https://icloud.com/x", False),
])
def test_icloud_credentials_may_follow_to_partition_hosts_over_https(url, allowed):
    assert credentials_may_reach(url, credential_hosts_for(ICLOUD)) is allowed


@pytest.mark.parametrize("server,url,allowed", [
    ("https://caldav.fastmail.com", "https://caldav.fastmail.com/dav/x", True),
    ("https://caldav.fastmail.com", "https://other.fastmail.com/x", False),
    ("https://p42-caldav.icloud.com", "https://p43-caldav.icloud.com/x", False),  # only the table's server
    ("http://caldav.icloud.com", "https://p42-caldav.icloud.com/x", False),
    ("https://NAS.lan:5006/dav", "https://nas.lan:8443/x", True),  # the host, whatever the port
    ("https://[fd12:3456::1]/", "https://[fd12:3456::1]/x", True),
])
def test_every_other_server_keeps_credentials_on_its_exact_host(server, url, allowed):
    assert credentials_may_reach(url, credential_hosts_for(server)) is allowed


@pytest.mark.parametrize("server", ["", "not a url", "https://"])
def test_a_server_without_a_host_has_no_credential_hosts(server):
    assert credential_hosts_for(server) == frozenset()
