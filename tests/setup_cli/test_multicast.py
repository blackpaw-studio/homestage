"""The multicast send probe, with the socket faked."""

from __future__ import annotations

from director.setup_cli.multicast import send_mdns_query


class FakeSocket:
    def __init__(self, *_args) -> None:
        self.sent, self.closed = [], False

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        self.closed = True

    def setblocking(self, _flag) -> None:
        pass

    def sendto(self, data, address) -> None:
        self.sent.append((data, address))


def test_sends_one_query_to_the_mdns_group_and_closes():
    sock = FakeSocket()

    send_mdns_query(lambda *_args: sock)

    assert [address for _data, address in sock.sent] == [("224.0.0.251", 5353)]
    assert sock.closed
