"""The HTTP client for URLs a user typed in: every hop is checked, credentials stay home, errors say little."""

import asyncio
import base64
import socket
import traceback

import pytest
from aiohttp import web
from aiohttp.abc import AbstractResolver

from director.agenda.source import NATIVE_REASONS, CalendarFailed
from director.net_policy import credential_hosts_for
from director.user_http import Request, UserHttp, UserReply

AUTH = {"Authorization": "Basic SENTINEL-CREDENTIAL"}
PUBLIC = "93.184.216.34"


class Names(AbstractResolver):
    """DNS from a table; a host that is not in it does not exist."""

    def __init__(self, table):
        self.table = table
        self.closed = False

    async def resolve(self, host, port=0, family=socket.AF_INET):
        if host not in self.table:
            raise OSError("no such host")
        return [{"hostname": host, "host": ip, "port": port, "family": socket.AF_INET6 if ":" in ip else socket.AF_INET,
                 "proto": 0, "flags": 0} for ip in self.table[host]]

    async def close(self):
        self.closed = True


class Wire:
    """A transport that answers from a URL table and records what it was asked to send."""

    def __init__(self, routes):
        self.routes = routes
        self.sent = []

    async def __call__(self, method, url, headers, body, max_body):
        self.sent.append((method, str(url), dict(headers), body))
        status, extra = self.routes[str(url)]
        return UserReply(status, str(url), extra, b"")

    async def close(self):
        pass


def moved(to, status=302):
    return status, {"Location": to}


OK = (200, {})


async def refusal(http, request, *, max_body=1000, timeout_s=5.0, credential_hosts=frozenset()) -> str:
    """The reason the send failed, after checking that nothing secret is in the exception's text."""
    with pytest.raises(CalendarFailed) as caught:
        await http.send(request, max_body, timeout_s, credential_hosts)
    text = "".join(traceback.format_exception(caught.value))
    assert "SENTINEL" not in text and "://" not in text
    assert caught.value.reason in NATIVE_REASONS
    return caught.value.reason


@pytest.fixture
async def make_http():
    made = []

    def make(**kwargs):
        made.append(UserHttp(**kwargs))
        return made[-1]

    yield make
    for http in made:
        await http.close()


@pytest.mark.parametrize("target", [
    "https://127.0.0.1/SENTINEL", "https://[::1]/", "https://[::ffff:127.0.0.1]/", "https://169.254.169.254/",
    "https://[fd00:ec2::254]/",
])
async def test_a_redirect_to_a_blocked_address_is_refused(make_http, target):
    wire = Wire({"https://cal.example/a": moved(target)})
    reason = await refusal(make_http(transport=wire), Request("GET", "https://cal.example/a"))
    assert reason == "address not allowed"
    assert len(wire.sent) == 1


async def test_a_blocked_literal_address_is_never_asked(make_http):
    wire = Wire({})
    assert await refusal(make_http(transport=wire), Request("GET", "https://127.0.0.1/SENTINEL")) == "address not allowed"
    assert await refusal(make_http(transport=wire), Request("GET", f"http://{PUBLIC}/SENTINEL")) == "address not allowed"
    assert wire.sent == []


@pytest.mark.parametrize("scheme,answers", [
    ("https", [PUBLIC, "127.0.0.1"]),
    ("https", ["::ffff:169.254.169.254"]),
    ("https", []),
    ("http", [PUBLIC]),
    ("http", ["192.168.1.9", PUBLIC]),
])
async def test_a_name_with_any_disallowed_answer_is_refused(make_http, scheme, answers):
    names = Names({"cal.example": answers})
    http = make_http(resolver=lambda: names)
    reason = await refusal(http, Request("GET", f"{scheme}://cal.example/SENTINEL"))
    assert reason == "address not allowed"


async def test_a_name_that_does_not_resolve_is_unreachable(make_http):
    http = make_http(resolver=lambda: Names({}))
    assert await refusal(http, Request("GET", "https://gone.example/SENTINEL")) == "unreachable"


async def test_https_is_never_downgraded(make_http):
    wire = Wire({"https://cal.example/a": moved("http://192.168.1.9/SENTINEL")})
    assert await refusal(make_http(transport=wire), Request("GET", "https://cal.example/a")) == "address not allowed"
    assert len(wire.sent) == 1


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
async def test_a_redirect_keeps_the_method_and_body_and_reports_the_answering_url(make_http, status):
    wire = Wire({"https://cal.example/a": moved("/b", status), "https://cal.example/b": OK})
    reply = await make_http(transport=wire).send(
        Request("REPORT", "https://cal.example/a", AUTH, b"<q/>"), 1000, 5.0, {"cal.example"})
    assert (reply.status, reply.url) == (200, "https://cal.example/b")
    assert wire.sent[1] == ("REPORT", "https://cal.example/b", AUTH, b"<q/>")


async def test_more_than_three_redirects_give_up(make_http):
    routes = {f"https://cal.example/{n}": moved(f"/{n + 1}") for n in range(5)}
    routes["https://cal.example/3"] = OK
    wire = Wire(routes)
    assert (await make_http(transport=wire).send(Request("GET", "https://cal.example/0"), 9, 5.0, ())).status == 200
    wire.routes["https://cal.example/3"] = moved("/4")
    assert await refusal(make_http(transport=wire), Request("GET", "https://cal.example/0")) == "unreachable"


async def test_a_redirect_without_a_location_is_the_answer(make_http):
    wire = Wire({"https://cal.example/a": (302, {})})
    assert (await make_http(transport=wire).send(Request("GET", "https://cal.example/a"), 9, 5.0, ())).status == 302


@pytest.mark.parametrize("target", ["https://other.example/SENTINEL", "//other.example/SENTINEL"])
async def test_credentials_are_not_sent_to_another_host(make_http, target):
    wire = Wire({"https://cal.example/a": moved(target)})
    reason = await refusal(make_http(transport=wire), Request("GET", "https://cal.example/a", AUTH),
                           credential_hosts={"cal.example"})
    assert reason == "redirected to another server"
    assert [url for _, url, _, _ in wire.sent] == ["https://cal.example/a"]


async def test_credentials_are_not_sent_first_to_a_host_outside_the_list(make_http):
    wire = Wire({})
    reason = await refusal(make_http(transport=wire), Request("PROPFIND", "https://foreign.example/home", AUTH),
                           credential_hosts={"cal.example"})
    assert reason == "redirected to another server"
    assert wire.sent == []


async def test_a_link_without_credentials_may_move_to_another_host(make_http):
    wire = Wire({"https://cal.example/a": moved("https://cdn.example/b"), "https://cdn.example/b": OK})
    assert (await make_http(transport=wire).send(Request("GET", "https://cal.example/a"), 9, 5.0, ())).status == 200


async def test_icloud_credentials_follow_to_a_partition_host(make_http):
    wire = Wire({"https://caldav.icloud.com/a": moved("https://p42-caldav.icloud.com/a"),
                 "https://p42-caldav.icloud.com/a": OK})
    hosts = credential_hosts_for("https://caldav.icloud.com")
    reply = await make_http(transport=wire).send(Request("GET", "https://caldav.icloud.com/a", AUTH), 9, 5.0, hosts)
    assert reply.status == 200
    assert wire.sent[1][2] == AUTH


LINK = "https://us%40er:SENTINEL@cal.example/a"
LINK_AUTH = {"Authorization": "Basic " + base64.b64encode(b"us@er:SENTINEL").decode()}


async def test_link_credentials_become_a_header_and_leave_the_url(make_http):
    wire = Wire({"https://cal.example/a": moved("/b"), "https://cal.example/b": OK})
    reply = await make_http(transport=wire).send(Request("GET", LINK), 9, 5.0, {"cal.example"})
    assert reply.url == "https://cal.example/b"
    assert [(url, headers) for _, url, headers, _ in wire.sent] == [
        ("https://cal.example/a", LINK_AUTH), ("https://cal.example/b", LINK_AUTH)]


async def test_link_credentials_obey_the_credential_hosts(make_http):
    wire = Wire({})
    reason = await refusal(make_http(transport=wire), Request("GET", LINK), credential_hosts={"other.example"})
    assert reason == "redirected to another server"
    assert wire.sent == []


async def test_link_credentials_do_not_follow_to_another_host(make_http):
    wire = Wire({"https://cal.example/a": moved("https://other.example/b")})
    reason = await refusal(make_http(transport=wire), Request("GET", LINK), credential_hosts={"cal.example"})
    assert reason == "redirected to another server"
    assert len(wire.sent) == 1


async def test_credentials_in_a_redirect_are_never_sent(make_http):
    wire = Wire({"https://cal.example/a": moved("https://u:pw@cdn.example/b"), "https://cdn.example/b": OK})
    await make_http(transport=wire).send(Request("GET", "https://cal.example/a"), 9, 5.0, ())
    assert wire.sent[1][1:3] == ("https://cdn.example/b", {})


@pytest.mark.parametrize("url,headers", [
    ("http://nas.lan/SENTINEL", AUTH),
    ("http://nas.lan/SENTINEL", {"cookie": "SENTINEL"}),
    ("http://u:SENTINEL@nas.lan/a", {}),
    ("http://u@nas.lan/SENTINEL", {}),
])
async def test_credentials_never_travel_over_plain_http(make_http, url, headers):
    wire = Wire({})
    reason = await refusal(make_http(transport=wire), Request("GET", url, headers), credential_hosts={"nas.lan"})
    assert reason == "address not allowed"
    assert wire.sent == []


async def test_secrets_stay_out_of_reprs():
    request = Request("GET", "https://cal.example/SENTINEL", AUTH, b"SENTINEL")
    reply = UserReply(200, "https://cal.example/SENTINEL", {"Set-Cookie": "SENTINEL"}, b"SENTINEL")
    assert "SENTINEL" not in repr(request) + repr(reply)


# The real transport, against a loopback server: only these tests may reach 127.0.0.1.

def loopback_only(ip, scheme):
    return ip == "127.0.0.1"


@pytest.fixture
async def server(aiohttp_server):
    seen = []

    async def echo(request):
        seen.append(request.headers)
        response = web.Response(body=await request.read(), headers={"ETag": '"v1"'})
        response.set_cookie("session", "abc")
        return response

    async def big(request):
        return web.Response(body=b"x" * 2001)

    async def zipped(request):
        response = web.Response(body=b"x" * 100_000)
        response.enable_compression(web.ContentCoding.gzip)
        return response

    async def hang(request):
        await asyncio.Event().wait()

    async def away(request):
        raise web.HTTPFound("http://blocked.test/SENTINEL")

    app = web.Application()
    app.router.add_route("*", "/echo", echo)
    app.router.add_get("/big", big)
    app.router.add_get("/zipped", zipped)
    app.router.add_get("/hang", hang)
    app.router.add_get("/away", away)
    started = await aiohttp_server(app, host="127.0.0.1")
    started.seen = seen
    return started


@pytest.fixture
def local(make_http, server):
    names = Names({"cal.test": ["127.0.0.1"], "blocked.test": ["10.9.9.9"]})
    http = make_http(resolver=lambda: names, allowed=loopback_only)
    return http, names, lambda path: f"http://cal.test:{server.port}{path}"


async def test_the_resolved_address_is_the_one_connected_to(local, server):
    http, _, url = local
    reply = await http.send(Request("REPORT", url("/echo"), body=b"<q/>"), 1000, 5.0, ())
    assert (reply.status, reply.body, reply.headers["etag"]) == (200, b"<q/>", '"v1"')
    assert len(server.seen) == 1


async def test_a_credentialed_http_request_to_an_allowed_host_sends_nothing(local, server):
    http, _, url = local
    request = Request("GET", url("/echo"), AUTH)
    assert await refusal(http, request, credential_hosts={"cal.test"}) == "address not allowed"
    assert server.seen == []


async def test_cookies_are_not_kept(local, server):
    http, _, url = local
    for _ in range(2):
        await http.send(Request("GET", url("/echo")), 1000, 5.0, ())
    assert "Cookie" not in server.seen[1]


async def test_a_redirect_to_a_name_that_resolves_to_a_blocked_address_is_refused(local):
    http, _, url = local
    assert await refusal(http, Request("GET", url("/away"))) == "address not allowed"


@pytest.mark.parametrize("path", ["/big", "/zipped"])
async def test_an_oversize_body_is_too_large(local, path):
    http, _, url = local
    assert await refusal(http, Request("GET", url(path)), max_body=2000) == "too large"


async def test_a_server_that_never_answers_times_out(local):
    http, _, url = local
    assert await refusal(http, Request("GET", url("/hang")), timeout_s=0.05) == "timed out"


async def test_a_header_clash_with_link_credentials_says_nothing_secret(local, server):
    http, _, _ = local
    request = Request("GET", f"http://u:SENTINEL@cal.test:{server.port}/echo", AUTH)
    assert await refusal(http, request, credential_hosts={"cal.test"}) == "unreachable"


async def test_close_releases_the_resolvers_and_may_be_repeated(local):
    http, names, url = local
    await http.send(Request("GET", url("/echo")), 1000, 5.0, ())
    await http.close()
    await http.close()
    assert names.closed


async def test_a_closed_client_sends_nothing_more():
    wire = Wire({"https://dav.example.com/": OK})
    http = UserHttp(transport=wire)
    await http.close()
    assert await refusal(http, Request("GET", "https://dav.example.com/")) == "unreachable"
    assert wire.sent == []


async def test_closing_during_a_redirect_stops_before_the_next_hop():
    class Closing(Wire):
        async def __call__(self, *args):
            await http.close()
            return await super().__call__(*args)

    wire = Closing({"https://a.example.com/": moved("https://b.example.com/"), "https://b.example.com/": OK})
    http = UserHttp(transport=wire)
    assert await refusal(http, Request("GET", "https://a.example.com/")) == "unreachable"
    assert [url for _, url, _, _ in wire.sent] == ["https://a.example.com/"]
