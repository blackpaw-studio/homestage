"""HaImages: an image entity's picture over HA's REST proxy, with the token kept out of logs."""

import io
import logging
from datetime import datetime, timezone

import aiohttp
import pytest
from aiohttp import web
from PIL import Image

from director.ha_image import MAX_IMAGE_BYTES, HaImages
from tests.fake_ha import TOKEN
from tests.fakes import FakeClock

T0 = datetime(2026, 12, 6, 19, 0, tzinfo=timezone.utc)
COURIER = "image.courier"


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
        app.router.add_get("/api/image_proxy/{entity_id}", self._image)
        return app

    async def _image(self, request: web.Request) -> web.StreamResponse:
        self.requests.append((request.match_info["entity_id"], request.headers.get("Authorization")))
        if self.status != 200:
            return web.Response(status=self.status, text=f"denied {request.headers.get('Authorization')}")
        return web.Response(body=self.body, content_type="image/png")


@pytest.fixture
async def env(aiohttp_server):
    server = Server()
    http = await aiohttp_server(server.app())
    session = aiohttp.ClientSession()
    clock = FakeClock(T0)
    images = HaImages(session, str(http.make_url("")).rstrip("/"), TOKEN, clock)
    yield server, images, clock
    await session.close()


async def test_fetches_with_the_bearer_token_and_decodes(env):
    server, images, _ = env
    img = await images.get(COURIER, "2026-12-06T19:00:00+00:00")
    assert img.size == (40, 30)
    assert server.requests == [(COURIER, f"Bearer {TOKEN}")]


async def test_an_unchanged_state_key_does_not_refetch_and_a_new_one_does(env):
    server, images, _ = env
    first = await images.get(COURIER, "k1")
    assert await images.get(COURIER, "k1") is first
    server.body = png(size=(10, 10))
    assert (await images.get(COURIER, "k2")).size == (10, 10)
    assert len(server.requests) == 2


async def test_an_oversize_body_gives_none(env):
    server, images, _ = env
    server.body = b"\x89PNG" + b"0" * MAX_IMAGE_BYTES
    assert await images.get(COURIER, "k1") is None


async def test_a_pixel_bomb_gives_none_without_decoding(env):
    server, images, _ = env
    server.body = png(size=(5000, 5000), color=(0, 0, 0))  # tiny file, 25 MP
    assert await images.get(COURIER, "k1") is None


async def test_garbage_bytes_give_none(env):
    server, images, _ = env
    server.body = b"not an image"
    assert await images.get(COURIER, "k1") is None


@pytest.mark.parametrize("status", [401, 404, 500])
async def test_an_error_status_gives_none_and_never_logs_the_token(env, caplog, status):
    server, images, _ = env
    server.status = status
    with caplog.at_level(logging.DEBUG):
        assert await images.get(COURIER, "k1") is None
    assert TOKEN not in caplog.text
    assert COURIER in caplog.text


async def test_a_failure_is_not_retried_for_a_minute_then_is(env):
    server, images, clock = env
    server.status = 500
    assert await images.get(COURIER, "k1") is None
    server.status = 200
    assert await images.get(COURIER, "k1") is None
    assert len(server.requests) == 1
    await clock.advance(60)
    assert (await images.get(COURIER, "k1")).size == (40, 30)


async def test_an_unreachable_ha_gives_none(env, caplog):
    _, _, clock = env
    async with aiohttp.ClientSession() as session:
        images = HaImages(session, "http://127.0.0.1:9", TOKEN, clock)
        with caplog.at_level(logging.DEBUG):
            assert await images.get(COURIER, "k1") is None
    assert TOKEN not in caplog.text


async def test_a_bad_entity_id_is_refused_without_a_request(env):
    server, images, _ = env
    assert await images.get("image.x/../../api/states", "k1") is None
    assert server.requests == []


def _ico_wrapping(png_bytes: bytes) -> bytes:
    import struct

    header = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack("<BBBBHHII", 0, 0, 0, 0, 1, 32, len(png_bytes), 22)
    return header + entry + png_bytes


def test_an_ico_wrapped_pixel_bomb_is_refused_before_any_decoder_runs(monkeypatch):
    from PIL import IcoImagePlugin

    from director.ha_image import decode_image

    decoded = []
    real_frame = IcoImagePlugin.IcoFile.frame
    monkeypatch.setattr(IcoImagePlugin.IcoFile, "frame",
                        lambda self, idx: decoded.append(idx) or real_frame(self, idx))
    assert decode_image(_ico_wrapping(png(size=(5000, 5000), color=(0, 0, 0)))) is None
    assert decoded == []


@pytest.mark.parametrize("fmt", ["BMP", "TIFF", "ICO"])
def test_only_web_image_formats_are_decoded(fmt):
    from director.ha_image import decode_image

    out = io.BytesIO()
    Image.new("RGB", (32, 32), (1, 2, 3)).save(out, fmt)
    assert decode_image(out.getvalue()) is None


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP", "GIF"])
def test_web_image_formats_decode(fmt):
    from director.ha_image import decode_image

    out = io.BytesIO()
    Image.new("RGB", (32, 32), (1, 2, 3)).save(out, fmt)
    assert decode_image(out.getvalue()).size == (32, 32)
