"""DirectorApi: how `setup` talks to the running director, and what each way of failing tells the agent."""

import socket

import aiohttp
import pytest
from aiohttp import web

from director.api import origin_guard
from director.config import Config
from director.setup_cli.director_api import DirectorApi
from director.setup_cli.result import UnreachableError, UserError


def config(port: int, bind_ip: str = "127.0.0.1") -> Config:
    return Config.model_validate({"hls": {}, "api": {"bind_ip": bind_ip, "port": port},
                                  "location": {"lat": 41.0, "lon": -122.4, "tz": "UTC"},
                                  "state_path": "/tmp/state.json"})


@pytest.fixture
async def http():
    async with aiohttp.ClientSession() as session:
        yield session


@pytest.fixture
def director(aiohttp_server, http):
    async def serve(handler, allowed_hosts=None) -> DirectorApi:
        app = web.Application(middlewares=[origin_guard(allowed_hosts)])
        app.router.add_route("*", "/api/thing", handler)
        server = await aiohttp_server(app)
        return DirectorApi(config(server.port), http)

    return serve


async def echo(request: web.Request) -> web.Response:
    body = await request.json() if request.can_read_body else None
    return web.json_response({"method": request.method, "body": body})


@pytest.mark.parametrize("method", ["GET", "POST", "PUT"])
async def test_requests_reach_the_director_at_the_configured_address(director, method):
    api = await director(echo)
    sent = None if method == "GET" else {"pin": "1234"}
    reply = await api.request(method, "/api/thing", json=sent)
    assert (reply.status, reply.body) == (200, {"method": method, "body": sent})


async def test_an_error_reply_is_returned_for_the_command_to_map(director):
    async def conflict(_request):
        return web.json_response({"error": "no_source"}, status=409)

    reply = await (await director(conflict)).request("POST", "/api/thing")
    assert (reply.status, reply.body) == (409, {"error": "no_source"})


async def test_forbidden_host_is_a_config_problem_naming_allowed_hosts(director):
    api = await director(echo, allowed_hosts=["homestage.lan:8780"])
    with pytest.raises(UserError) as caught:
        await api.request("GET", "/api/thing")
    assert caught.value.code == "forbidden_host"
    assert "allowed_hosts" in caught.value.fix and "127.0.0.1:" in caught.value.fix


async def test_refused_connection_says_to_start_the_director(http):
    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))
        port = closed.getsockname()[1]
    with pytest.raises(UnreachableError) as caught:
        await DirectorApi(config(port), http).request("GET", "/api/thing")
    assert caught.value.code == "director_unreachable"
    assert caught.value.fix.startswith("start the director first")


async def test_timeout_says_to_start_the_director():
    class Hangs:
        def request(self, *_args, **_kwargs):
            raise TimeoutError

    with pytest.raises(UnreachableError) as caught:
        await DirectorApi(config(8780), Hangs()).request("GET", "/api/thing")
    assert caught.value.code == "director_unreachable"


async def test_a_reply_that_is_not_json_means_something_else_owns_the_port(director):
    async def page(_request):
        return web.Response(text="<html>a router login</html>", content_type="text/html")

    with pytest.raises(UnreachableError) as caught:
        await (await director(page)).request("GET", "/api/thing")
    assert caught.value.code == "unexpected_director_reply"


def test_an_ipv6_bind_address_is_bracketed():
    assert DirectorApi(config(8780, "::1"), None).base_url == "http://[::1]:8780"
