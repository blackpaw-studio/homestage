"""The app icon API: listing, upload caps and types, the served PNG, removal, and the origin guard."""

from __future__ import annotations

import io
import logging
from datetime import datetime, timezone

import pytest
from PIL import Image

from director.api import MAX_BODY_BYTES, build_api_app
from director.api_app_icons import install_app_icons
from director.app_icons.resolver import IconResolver
from director.app_icons.uploads import MAX_UPLOAD_BYTES, IconUploads
from tests.fakes import FakeClock
from tests.test_app_icon_resolver import FakeLookup, Spawner

T0 = datetime(2026, 12, 8, 20, tzinfo=timezone.utc)
APP, OTHER = "com.example.player", "com.example.other"
HOST = "homeview.example:8780"


class _Control:
    def status(self):
        return {}

    async def play_now(self, source_id=None, duration_min=None):
        pass

    async def stop(self):
        pass

    async def skip_today(self):
        pass


def image_bytes(fmt: str = "PNG", size: tuple[int, int] = (256, 256), noise: bool = False) -> bytes:
    image = Image.effect_noise(size, 80).convert("RGB") if noise else Image.new("RGB", size, (20, 90, 200))
    out = io.BytesIO()
    image.save(out, fmt)
    return out.getvalue()


@pytest.fixture
def lookup() -> FakeLookup:
    return FakeLookup()


@pytest.fixture
async def client(aiohttp_client, tmp_path, lookup):
    resolver = IconResolver(IconUploads(tmp_path / "uploads"), lookup, Spawner(), FakeClock(T0))
    app = build_api_app(_Control(), allowed_hosts=[HOST])
    install_app_icons(app, resolver, lambda: {APP: "Example+", OTHER: None})
    return await aiohttp_client(app, headers={"Host": HOST})


async def test_the_listing_names_each_reported_app_and_its_source(client, lookup):
    lookup.icons[("us", OTHER)] = Image.new("RGB", (512, 512))
    resp = await client.get("/api/app-icons")
    assert resp.status == 200
    assert await resp.json() == {"apps": [{"bundle_id": OTHER, "name": None, "source": "itunes"},
                                          {"bundle_id": APP, "name": "Example+", "source": None}]}


async def test_an_upload_over_the_global_json_cap_is_stored_and_served_as_png(client):
    body = image_bytes(noise=True, size=(512, 512))
    assert MAX_BODY_BYTES < len(body) <= MAX_UPLOAD_BYTES
    resp = await client.put(f"/api/app-icons/{APP}", data=body, headers={"Content-Type": "image/png"})
    assert resp.status == 200 and await resp.json() == {"bundle_id": APP, "source": "upload"}
    served = await client.get(f"/api/app-icons/{APP}")
    assert served.status == 200 and served.headers["Content-Type"] == "image/png"
    assert served.headers["X-Content-Type-Options"] == "nosniff"
    assert Image.open(io.BytesIO(await served.read())).size == (512, 512)
    listing = await (await client.get("/api/app-icons")).json()
    assert {"bundle_id": APP, "name": "Example+", "source": "upload"} in listing["apps"]


async def test_the_content_type_header_is_not_trusted(client):
    resp = await client.put(f"/api/app-icons/{APP}", data=image_bytes("JPEG"), headers={"Content-Type": "image/svg+xml"})
    assert resp.status == 200
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    resp = await client.put(f"/api/app-icons/{OTHER}", data=svg, headers={"Content-Type": "image/png"})
    assert resp.status == 415 and await resp.json() == {"error": "unsupported_type"}


@pytest.mark.parametrize(("body", "status", "code"), [
    (image_bytes("GIF"), 415, "unsupported_type"),
    (image_bytes("WEBP"), 415, "unsupported_type"),
    (image_bytes("PNG")[:100], 400, "bad_image"),
    (image_bytes("PNG", (32, 32)), 400, "bad_size"),
    (b"", 400, "bad_image"),
])
async def test_bad_uploads_answer_with_their_code(client, body, status, code):
    resp = await client.put(f"/api/app-icons/{APP}", data=body)
    assert resp.status == status and await resp.json() == {"error": code}
    assert (await client.get(f"/api/app-icons/{APP}")).status == 404


async def test_a_declared_length_over_the_cap_is_refused_before_reading(client):
    resp = await client.put(f"/api/app-icons/{APP}", data=b"x" * (MAX_UPLOAD_BYTES + 1))
    assert resp.status == 413 and await resp.json() == {"error": "too_large"}


async def test_a_chunked_body_over_the_cap_is_refused(client):
    async def chunks():
        for _ in range(MAX_UPLOAD_BYTES // (64 * 1024) + 2):
            yield b"\0" * (64 * 1024)

    resp = await client.put(f"/api/app-icons/{APP}", data=chunks())
    assert resp.status == 413 and await resp.json() == {"error": "too_large"}


async def test_an_unreported_or_invalid_bundle_id_is_refused(client):
    resp = await client.put("/api/app-icons/com.example.never-seen", data=image_bytes())
    assert resp.status == 404 and await resp.json() == {"error": "unknown_app"}
    for bad in ("..%2Fescape", "a%2Fb", "%2E%2E", "x" * 200):
        resp = await client.put(f"/api/app-icons/{bad}", data=image_bytes())
        assert resp.status in (400, 404), bad
        assert (await client.get(f"/api/app-icons/{bad}")).status in (400, 404)


async def test_remove_drops_the_upload_and_falls_back_to_the_lookup(client, lookup):
    lookup.icons[("us", APP)] = Image.new("RGB", (512, 512))
    await client.put(f"/api/app-icons/{APP}", data=image_bytes())
    resp = await client.delete(f"/api/app-icons/{APP}")
    assert resp.status == 200 and await resp.json() == {"bundle_id": APP, "source": "itunes", "removed": True}
    again = await client.delete(f"/api/app-icons/{APP}")
    assert (await again.json())["removed"] is False
    assert (await client.get(f"/api/app-icons/{APP}")).status == 200  # the iTunes icon


async def test_writes_from_another_origin_or_host_are_forbidden(client):
    resp = await client.put(f"/api/app-icons/{APP}", data=image_bytes(), headers={"Origin": "http://evil.example"})
    assert resp.status == 403
    resp = await client.delete(f"/api/app-icons/{APP}", headers={"Host": "rebound.example"})
    assert resp.status == 403
    resp = await client.get("/api/app-icons", headers={"Host": "rebound.example"})
    assert resp.status == 403


async def test_the_json_routes_keep_the_global_body_cap(client):
    resp = await client.post("/play-now", data=b"{" + b" " * MAX_BODY_BYTES + b"}",
                             headers={"Content-Type": "application/json"})
    assert resp.status == 413


async def test_logs_never_carry_upload_bytes(client, caplog):
    with caplog.at_level(logging.DEBUG):
        await client.put(f"/api/app-icons/{APP}", data=b"\x89PNG\r\n\x1a\nSENTINEL-BYTES")
    assert "SENTINEL" not in caplog.text
