"""HaCamera: a camera entity's still over HA's REST proxy, with the token kept out of logs."""

import io
import logging

import aiohttp
import pytest
from aiohttp import web
from PIL import Image

from director.ha_camera import HaCamera
from director.ha_image import MAX_IMAGE_BYTES
from tests.fake_ha import TOKEN

PRINTER = "camera.printer"


def png(size=(40, 30), color=(200, 30, 30)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return out.getvalue()


class Server:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str | None]] = []
        self.status = 200
        self.body = png()

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/api/camera_proxy/{entity_id}", self._camera)
        app.router.add_get("/elsewhere", self._elsewhere)
        return app

    async def _camera(self, request: web.Request) -> web.StreamResponse:
        self.requests.append((request.match_info["entity_id"], request.headers.get("Authorization")))
        if self.status == 302:
            raise web.HTTPFound("/elsewhere")
        if self.status != 200:
            return web.Response(status=self.status, text=f"denied {request.headers.get('Authorization')}")
        return web.Response(body=self.body, content_type="image/png")

    async def _elsewhere(self, request: web.Request) -> web.StreamResponse:
        self.requests.append(("elsewhere", request.headers.get("Authorization")))
        return web.Response(body=png(), content_type="image/png")


@pytest.fixture
async def env(aiohttp_server):
    server = Server()
    http = await aiohttp_server(server.app())
    session = aiohttp.ClientSession()
    camera = HaCamera(session, str(http.make_url("")).rstrip("/"), TOKEN)
    yield server, camera
    await session.close()


async def test_fetches_the_still_with_the_bearer_token_and_decodes(env):
    server, camera = env
    img = await camera.snapshot(PRINTER)
    assert img.size == (40, 30)
    assert server.requests == [(PRINTER, f"Bearer {TOKEN}")]


async def test_every_call_fetches_again(env):
    server, camera = env
    await camera.snapshot(PRINTER)
    server.body = png(size=(10, 10))
    assert (await camera.snapshot(PRINTER)).size == (10, 10)
    assert len(server.requests) == 2


async def test_a_redirect_is_not_followed(env):
    server, camera = env
    server.status = 302
    assert await camera.snapshot(PRINTER) is None
    assert [name for name, _ in server.requests] == [PRINTER]  # the token went nowhere else


@pytest.mark.parametrize("status", [401, 404, 500])
async def test_an_error_status_gives_none_and_logs_neither_the_token_nor_the_path(env, caplog, status):
    server, camera = env
    server.status = status
    with caplog.at_level(logging.DEBUG):
        assert await camera.snapshot(PRINTER) is None
    ours = " ".join(r.getMessage() for r in caplog.records if r.name.startswith("director"))  # not the fake server's access log
    assert ours
    assert TOKEN not in ours and "camera_proxy" not in ours


@pytest.mark.parametrize("entity_id", ["image.printer", "camera.Printer", "camera.", "camera.a/../b", "camera.a?x=1"])
async def test_a_bad_id_is_refused_without_a_request(env, entity_id):
    server, camera = env
    assert await camera.snapshot(entity_id) is None
    assert server.requests == []


async def test_an_oversize_body_gives_none(env):
    server, camera = env
    server.body = b"\x89PNG" + b"0" * MAX_IMAGE_BYTES
    assert await camera.snapshot(PRINTER) is None


async def test_a_pixel_bomb_gives_none(env):
    server, camera = env
    server.body = png(size=(5000, 5000), color=(0, 0, 0))
    assert await camera.snapshot(PRINTER) is None
