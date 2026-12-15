"""CardSnapshots: one JPEG per card source, single-flight, cached for 2 s (E10); CardKit.preview."""

import asyncio
import io
from datetime import datetime, timezone
from types import MappingProxyType

import pytest
from PIL import Image

from director.card.render import RenderResult
from director.card.service import PREVIEW_FETCH_TIMEOUT_S, CardKit
from director.card.snapshots import JPEG_QUALITY, SNAPSHOT_TTL_S, CardSnapshots, encode_jpeg
from director.config import RetryConfig
from director.ha import EntityData
from director.map_tiles import MapTiles
from director.rules import Card, CardField, CardSource
from director.settings import EffectiveSettings
from tests.fakes import FakeClock, settle

T0 = datetime(2026, 12, 6, 0, 30, tzinfo=timezone.utc)


class FakeFrames:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.encoded: list[tuple[int, int]] = []
        self.gate: asyncio.Event | None = None

    async def jpeg(self, image: Image.Image) -> bytes:
        self.encoded.append(image.size)
        return encode_jpeg(image)

    async def preview(self, source_id: str) -> Image.Image:
        self.calls.append(source_id)
        if self.gate is not None:
            await self.gate.wait()
        if source_id == "gone":
            raise LookupError(source_id)
        return Image.new("RGB", (32, 32), (len(self.calls) * 40, 0, 0))


@pytest.fixture
def snaps():
    frames, clock = FakeFrames(), FakeClock(T0)
    return CardSnapshots(frames, clock), frames, clock


async def test_a_snapshot_is_a_jpeg_of_the_rendered_frame(snaps):
    snapshots, frames, _ = snaps
    snap = await snapshots.get("delivery")
    image = Image.open(io.BytesIO(snap.jpeg))
    assert image.format == "JPEG" and image.size == (32, 32) and snap.size == (32, 32)
    assert frames.calls == ["delivery"]


async def test_encode_runs_on_pool(snaps):
    snapshots, frames, _ = snaps
    await snapshots.get("delivery")
    assert frames.encoded == [(32, 32)]  # through the kit's jpeg, which runs on the render pool


async def test_concurrent_requests_share_one_render(snaps):
    snapshots, frames, _ = snaps
    frames.gate = asyncio.Event()
    pending = [asyncio.ensure_future(snapshots.get("delivery")) for _ in range(3)]
    await settle()
    frames.gate.set()
    results = await asyncio.gather(*pending)
    assert frames.calls == ["delivery"] and len({r.jpeg for r in results}) == 1


async def test_a_snapshot_is_reused_for_two_seconds_then_rendered_again(snaps):
    snapshots, frames, clock = snaps
    first = await snapshots.get("delivery")
    await clock.advance(SNAPSHOT_TTL_S - 0.1)
    assert await snapshots.get("delivery") is first
    await clock.advance(0.1)
    assert (await snapshots.get("delivery")).jpeg != first.jpeg
    assert frames.calls == ["delivery", "delivery"]


async def test_clear_drops_cached_snapshots_so_a_save_shows_at_once(snaps):
    snapshots, frames, _ = snaps
    await snapshots.get("delivery")
    snapshots.clear()
    await snapshots.get("delivery")
    assert frames.calls == ["delivery", "delivery"]


async def test_sources_are_cached_apart(snaps):
    snapshots, frames, _ = snaps
    await snapshots.get("a")
    await snapshots.get("b")
    assert frames.calls == ["a", "b"]


async def test_an_unknown_card_raises_lookup_error_and_is_not_cached(snaps):
    snapshots, frames, _ = snaps
    for _ in range(2):
        with pytest.raises(LookupError):
            await snapshots.get("gone")
    assert frames.calls == ["gone", "gone"]


def test_the_jpeg_quality_is_85():
    assert JPEG_QUALITY == 85


# ---- CardKit.preview: fetch what the first render lacks, then render again ------------------

CARD = CardSource(id="delivery", name="Delivery", kind="card", card=Card(
    title="Delivery", fields=(CardField(label="PIN", entity_id="sensor.pin"),), image_entity="image.courier"))
TEMPLATE = "https://tiles.example/{z}/{x}/{y}.png"


class KitHa:
    connected = True
    home = None

    def entity(self, entity_id):
        return {"image.courier": EntityData("t1", MappingProxyType({}))}.get(entity_id)

    def add_listener(self, listener):
        return lambda: None


class KitRenderer:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.stamps: list = []

    def render(self, card, ha, now, *, image, tile, map_tiles, api_key, motion=None, image_at=None):
        got = tile(15, 1, 2)
        self.stamps.append(image_at)
        self.calls.append({"image": image, "tile": got})
        missing = () if got is not None else ((15, 1, 2),)
        return RenderResult(Image.new("RGB", (8, 8)), None, missing)


class KitTiles:
    def __init__(self) -> None:
        self.store: dict = {}
        self.gate = asyncio.Event()

    def cached(self, template, z, x, y, key):
        return self.store.get((z, x, y))

    async def get(self, template, z, x, y, key):
        await self.gate.wait()
        self.store[(z, x, y)] = Image.new("RGB", (512, 512))
        return self.store[(z, x, y)]


class KitImages:
    def __init__(self) -> None:
        self.requests: list = []
        self.gate = asyncio.Event()
        self.picture = Image.new("RGB", (4, 4))

    async def get(self, entity_id, state_key):
        self.requests.append((entity_id, state_key))
        await self.gate.wait()
        return self.picture


def kit_env():
    clock, renderer, tiles, images = FakeClock(T0), KitRenderer(), KitTiles(), KitImages()
    settings = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=(CARD,), rules=(),
                                 map_tiles=MapTiles(TEMPLATE, "a"))
    kit = CardKit(renderer=renderer, ha=KitHa(), images=images, tiles=tiles, clock=clock,
                  settings=lambda: settings, key_env=None, environ={})
    return kit, clock, renderer, tiles, images


async def test_preview_fetches_missing_tiles_and_the_picture_then_renders_with_them():
    kit, _, renderer, tiles, images = kit_env()
    tiles.gate.set()
    images.gate.set()
    await kit.preview("delivery")
    assert images.requests == [("image.courier", "t1")]
    assert renderer.calls[-1]["image"] is images.picture and renderer.calls[-1]["tile"] is not None


async def test_preview_gives_up_waiting_after_the_timeout_and_renders_what_it_has():
    kit, clock, renderer, tiles, images = kit_env()
    task = asyncio.ensure_future(kit.preview("delivery"))
    await settle()
    assert not task.done()
    await clock.advance(PREVIEW_FETCH_TIMEOUT_S)
    await task
    assert renderer.calls[-1] == {"image": None, "tile": None}
    tiles.gate.set()  # the late fetches still finish and fill the tile cache for the next preview
    images.gate.set()
    await settle()
    assert tiles.store and not kit.background


async def test_preview_of_a_stream_or_missing_source_raises_lookup_error():
    kit, *_ = kit_env()
    with pytest.raises(LookupError):
        await kit.preview("nope")



class KitCamera:
    def __init__(self) -> None:
        self.requests: list[str] = []
        self.picture = Image.new("RGB", (4, 4))

    async def snapshot(self, entity_id):
        self.requests.append(entity_id)
        return self.picture


async def test_preview_of_a_camera_card_fetches_a_still_through_the_camera_and_stamps_it():
    ha = KitHa()
    ha.entity = lambda entity_id: EntityData("idle", MappingProxyType({}))
    camera, images, clock, renderer = KitCamera(), KitImages(), FakeClock(T0), KitRenderer()
    card = CardSource(id="print", name="Print", kind="card", card=Card(
        title="Print", fields=(CardField(label="Done", entity_id="sensor.pin"),), image_entity="camera.printer"))
    settings = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=(card,), rules=(),
                                 map_tiles=MapTiles(TEMPLATE, "a"))
    kit = CardKit(renderer=renderer, ha=ha, images=images, camera=camera, tiles=None, clock=clock,
                  settings=lambda: settings, key_env=None, environ={})
    await kit.preview("print")
    assert camera.requests == ["camera.printer"] and images.requests == []
    assert renderer.calls[-1]["image"] is camera.picture and renderer.stamps[-1] == clock.now()
