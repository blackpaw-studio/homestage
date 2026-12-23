"""Can this computer send an mDNS query at all?

pyatv swallows send errors, so a blocked send (macOS without Local Network permission: errno 65) looks
exactly like an empty network.
"""

from __future__ import annotations

import socket
from collections.abc import Callable

MDNS_ADDRESS = ("224.0.0.251", 5353)
# One standard query: PTR _airplay._tcp.local, class IN.
_QUERY = b"\x00\x00\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00\x08_airplay\x04_tcp\x05local\x00\x00\x0c\x00\x01"


def send_mdns_query(open_socket: Callable[..., socket.socket] = socket.socket) -> None:
    """Send one query without waiting for replies; raises OSError if it cannot leave this computer."""
    with open_socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setblocking(False)
        sock.sendto(_QUERY, MDNS_ADDRESS)
