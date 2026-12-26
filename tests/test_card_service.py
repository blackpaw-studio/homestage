"""CardKit: builds a card's feed and one-off frames from the current settings."""

import asyncio
import io
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone

import pytest
from PIL import Image, ImageChops

from director.card.header_feed import TransparentOverlay
from director.card.render import CardRenderer
from director.card.event.model import EventKit, EventSessions, EventSpec, Song
from director.card.render import RenderResult
from director.card.service import CardKit, headed, with_header
from director.config import RetryConfig
from director.map_tiles import MapTiles
from director.rules import Card, CardSource, StreamOverlay, StreamSource
from director.settings import EffectiveSettings
from tests.card_scenes import DELIVERY, DELIVERY_ENTITIES, PANEL_CARD, TZ, FakeHaView, fake_tile
from tests.fakes import DEADLOCK_GUARD_S, FakeClock
from tests.render_fakes import Concurrency, CountingPool, SignallingAsyncLock, inline_counting_pool

T0 = datetime(2026, 12, 6, 0, 30, tzinfo=timezone.utc)
CARD = CardSource(id="delivery", name="Delivery", kind="card", card=DELIVERY)
CAM = StreamSource(id="cam", name="Cam", url="https://cam.example/x.m3u8")
KEYED = MapTiles("https://t.example/{z}/{x}/{y}.png?key={key}", "© T")


class Ha(FakeHaView):
    def add_listener(self, listener):
        return lambda: None


class Tiles:
    def __init__(self):
        self.keys = []

    def cached(self, template, z, x, y, key):
        self.keys.append(key)
        return fake_tile(z, x, y)

    async def get(self, template, z, x, y, key):
        return fake_tile(z, x, y)


def kit(tiles=KEYED, environ=None, key_env="TILE_KEY", **kw) -> CardKit:
    settings = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=(CAM, CARD), rules=(), map_tiles=tiles)
    return CardKit(renderer=CardRenderer(96, TZ), ha=Ha(entities=DELIVERY_ENTITIES), images=None, tiles=Tiles(),
                   clock=FakeClock(T0), settings=lambda: settings, key_env=key_env,
                   environ=environ if environ is not None else {}, **kw)


def test_feed_builds_a_card_feed_for_a_card_source():
    feed = kit().feed("delivery")
    assert feed is not None


@pytest.mark.parametrize("source_id", ["cam", "nope"])
def test_feed_refuses_anything_but_a_saved_card(source_id):
    with pytest.raises(LookupError):
        kit().feed(source_id)


def test_a_frame_without_any_key_renders_the_no_map_layout():
    result = kit().frame("delivery")
    assert result.content.variant == "no_map"
    assert result.image.size == (96, 96)


def test_the_env_key_makes_the_map_usable_and_reaches_the_tile_lookup():
    k = kit(environ={"TILE_KEY": "ENVKEY"})
    assert k.frame("delivery").content.variant == "map"
    assert set(k.tiles.keys) == {"ENVKEY"}


def test_a_stored_key_wins_over_the_env_key():
    k = kit(tiles=replace(KEYED, api_key="STORED"), environ={"TILE_KEY": "ENVKEY"})
    k.frame("delivery")
    assert set(k.tiles.keys) == {"STORED"}


def test_map_ready_reports_whether_maps_can_be_drawn():
    assert kit().map_ready() is False
    assert kit(environ={"TILE_KEY": "x"}).map_ready() is True
    assert kit(tiles=MapTiles("https://t.example/{z}/{x}/{y}.png", "a")).map_ready() is True


# ---- Now Playing ---------------------------------------------------------------------------------

from director.card.np_feed import NowPlayingFeed  # noqa: E402
from director.card.np_render import NowPlayingRenderer  # noqa: E402
from director.card.service import NowPlayingKit  # noqa: E402
from director.now_playing_state import NpState  # noqa: E402
from director.rules import NowPlaying, NowPlayingSource  # noqa: E402

TV = NowPlayingSource(id="den-tv", name="Den TV", kind="now_playing", now_playing=NowPlaying(device_id="den"))


class Live:
    def state(self, device_id):
        return NpState(status="connected", play_state="idle") if device_id == "den" else None

    def artwork(self, device_id):
        return None

    def name(self, device_id):
        return "Den" if device_id == "den" else None

    def add_listener(self, listener):
        return lambda: None


def np_kit(wired: bool = True) -> tuple[CardKit, list]:
    renderers = []

    def renderer():
        renderers.append(NowPlayingRenderer(96, TZ))
        return renderers[-1]

    settings = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=(CAM, CARD, TV), rules=())
    made = CardKit(renderer=CardRenderer(96, TZ), ha=Ha(entities=DELIVERY_ENTITIES), images=None, tiles=Tiles(),
                   clock=FakeClock(T0), settings=lambda: settings, key_env=None, environ={},
                   now_playing=NowPlayingKit(live=Live(), renderer=renderer, preview=NowPlayingRenderer(96, TZ))
                   if wired else None)
    return made, renderers


def test_feed_builds_a_now_playing_feed_with_its_own_renderer():
    made, renderers = np_kit()
    first, second = made.feed("den-tv"), made.feed("den-tv")
    assert isinstance(first, NowPlayingFeed) and isinstance(second, NowPlayingFeed)
    assert len(renderers) == 2 and renderers[0] is not renderers[1]


def test_without_now_playing_a_now_playing_source_has_no_feed():
    with pytest.raises(LookupError):
        np_kit(wired=False)[0].feed("den-tv")


async def test_preview_renders_now_playing_from_the_live_state():
    made, _ = np_kit()
    image = await made.preview("den-tv")
    assert image.size == (96, 96)
    with pytest.raises(LookupError):
        await made.preview("den-tv", now=T0)  # Now Playing keeps no history to replay


async def test_an_ha_player_source_previews_by_its_entity_id():
    speaker = NowPlayingSource(id="kitchen", name="Kitchen", kind="now_playing",
                               now_playing=NowPlaying(entity_id="media_player.kitchen_speaker"))
    seen: list[str] = []

    class HaLive(Live):
        def state(self, key):
            seen.append(key)
            return NpState()

    settings = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=(speaker,), rules=())
    made = CardKit(renderer=CardRenderer(96, TZ), ha=Ha(entities=DELIVERY_ENTITIES), images=None, tiles=Tiles(),
                   clock=FakeClock(T0), settings=lambda: settings, key_env=None, environ={},
                   now_playing=NowPlayingKit(live=HaLive(), renderer=lambda: NowPlayingRenderer(96, TZ),
                                             preview=NowPlayingRenderer(96, TZ)))
    await made.preview("kitchen")
    assert seen and set(seen) == {"media_player.kitchen_speaker"}


# ---- a stream's overlay panel ---------------------------------------------------------------------

from director.card.panel_render import OVERLAY_SIZE, PanelCardRenderer  # noqa: E402
from director.rules import StreamOverlay  # noqa: E402
from tests.card_scenes import PANEL_CARD, PRINT_ENTITIES  # noqa: E402


class Cameras:
    def __init__(self):
        self.requests = []

    async def snapshot(self, entity_id):
        self.requests.append(entity_id)
        return None


def overlay_kit(card=PANEL_CARD) -> tuple[CardKit, Cameras]:
    printer = StreamSource(id="printer", name="Printer", camera_entity="camera.printer",
                           overlay=StreamOverlay(card=card))
    settings = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=(CAM, CARD, printer), rules=())
    cameras = Cameras()
    return CardKit(renderer=CardRenderer(96, TZ), ha=Ha(entities=PRINT_ENTITIES), images=None, tiles=None,
                   clock=FakeClock(T0), settings=lambda: settings, key_env=None, environ={},
                   camera=cameras, panel_renderer=PanelCardRenderer(TZ)), cameras


async def test_an_overlay_feed_renders_the_panel_as_rgba_at_the_overlay_size():
    kit_, _ = overlay_kit()
    feed = kit_.overlay_feed("printer")
    await feed.start()
    try:
        assert len(feed.frame_bytes()) == OVERLAY_SIZE[0] * OVERLAY_SIZE[1] * 4
    finally:
        await feed.stop()


async def test_an_overlay_cards_image_is_ignored_the_video_is_its_picture():
    kit_, cameras = overlay_kit(PANEL_CARD.model_copy(update={"image_entity": "camera.other"}))
    feed = kit_.overlay_feed("printer")
    await feed.start()
    await feed.stop()
    assert cameras.requests == []


@pytest.mark.parametrize("source_id", ["delivery", "cam", "nope"])
def test_only_a_stream_with_an_overlay_has_an_overlay_feed(source_id):
    kit_, _ = overlay_kit()
    with pytest.raises(LookupError):
        kit_.overlay_feed(source_id)


def test_every_feed_gets_its_own_renderer_so_a_header_repaint_never_returns_another_feeds_frame():
    from director.card.service import with_header

    made = []

    def new_renderer():
        made.append(with_header(CardRenderer(96, TZ), TZ))
        return made[-1]

    other = CardSource(id="other", name="Other", kind="card", card=DELIVERY.model_copy(update={"title": "Other"}))
    settings = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=(CAM, CARD, other), rules=(),
                                 map_tiles=KEYED)
    k = CardKit(renderer=CardRenderer(96, TZ), ha=Ha(entities=DELIVERY_ENTITIES), images=None, tiles=Tiles(),
                clock=FakeClock(T0), settings=lambda: settings, key_env=None, environ={}, new_renderer=new_renderer)
    a, b = k.feed("delivery"), k.feed("other")
    assert len(made) == 2 and made[0] is not made[1]
    kw = dict(image=None, tile=lambda z, x, y: None, map_tiles=KEYED, api_key=None)
    first = made[0].render(CARD.card, k.ha, T0, **kw)
    made[1].render(other.card, k.ha, T0, **kw)
    assert made[0].repaint(T0).image.tobytes() == first.image.tobytes()
    assert a is not b


# ---- the render pool ---------------------------------------------------------------------------------------------


class GatedRenderer:
    """A card renderer whose first render blocks on `gate`; notes how many renders run at once."""

    def __init__(self, loop, progress: asyncio.Event) -> None:
        self._inner = CardRenderer(96, TZ)
        self._loop, self._progress = loop, progress
        self.gate = threading.Event()
        self.entered: asyncio.Queue[int] = asyncio.Queue()
        self.concurrency = Concurrency()
        self._count = 0
        self._count_lock = threading.Lock()

    def render(self, *args, **kwargs):
        with self.concurrency:
            with self._count_lock:
                self._count += 1
                n = self._count
            self._loop.call_soon_threadsafe(self.entered.put_nowait, n)
            if n == 1:
                assert self.gate.wait(DEADLOCK_GUARD_S)
            else:
                self._loop.call_soon_threadsafe(self._progress.set)  # a second render got in
            return self._inner.render(*args, **kwargs)


async def test_preview_renders_on_pool_one_at_a_time():
    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="render")
    try:
        progress = asyncio.Event()
        renderer = GatedRenderer(asyncio.get_running_loop(), progress)
        pool = CountingPool(executor)
        k = kit(tiles=MapTiles("https://t.example/{z}/{x}/{y}.png", "© T"), pool=pool,
                preview_lock=SignallingAsyncLock(progress))
        k = replace(k, renderer=renderer)
        first = asyncio.create_task(k.preview("delivery"))
        assert await renderer.entered.get() == 1
        second = asyncio.create_task(k.preview("delivery"))
        await progress.wait()  # the second preview either queued on the lock or got a render in
        renderer.gate.set()
        await asyncio.gather(first, second)
        assert renderer.concurrency.most == 1
        assert set(pool.submitted) == {"preview"}
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


async def test_feeds_inherit_kit_pool():
    pool = inline_counting_pool()
    overlaid = StreamSource(id="overlaid", name="O", url="https://cam.example/y.m3u8",
                            overlay=StreamOverlay(card=PANEL_CARD))
    settings = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=(CAM, CARD, overlaid), rules=(),
                                 map_tiles=KEYED)
    k = CardKit(renderer=CardRenderer(96, TZ), ha=Ha(entities=DELIVERY_ENTITIES), images=None, tiles=Tiles(),
                clock=FakeClock(T0), settings=lambda: settings, key_env=None, environ={}, pool=pool,
                panel_renderer=CardRenderer(96, TZ),
                new_header_renderer=lambda: with_header(TransparentOverlay(), TZ))
    for feed in (k.feed("delivery"), k.overlay_feed("cam"), k.overlay_feed("overlaid")):
        await feed.start()
        await feed.stop()
    assert pool.submitted == ["card", "header_repaint", "card"]


async def test_jpeg_encodes_on_the_pool():
    pool = inline_counting_pool()
    jpeg = await kit(pool=pool).jpeg(Image.new("RGB", (16, 16), (200, 10, 10)))
    assert Image.open(io.BytesIO(jpeg)).format == "JPEG"
    assert pool.submitted == ["preview"]


# ---- event cards ----------------------------------------------------------------------------------

PARTY = CardSource(id="party", name="Party", kind="card", card=Card(
    title="Robin's birthday", layout="event",
    event={"type": "birthday", "name": "Robin", "player": {"entity_id": "media_player.den"}}))


class FakeFeed:
    def __init__(self, *args):
        self.args = args


def event_kit(monkeypatch, wired: bool = True) -> tuple[CardKit, EventKit, list]:
    stills = []

    def still(spec, song, size):
        stills.append((spec, song, size))
        return RenderResult(Image.new("RGB", (size, size)), None, ())

    monkeypatch.setattr("director.card.service.EventFeed", FakeFeed)
    monkeypatch.setattr("director.card.service.render_still", still)
    monkeypatch.setattr("director.card.event.still.render_still", still)
    monkeypatch.setattr("director.card.service.current_song",
                        lambda live, player: Song(title=f"{live} {player}"))
    event = EventKit(live="live", headed=lambda inner: inner, sessions=EventSessions(),
                     frame_pool=inline_counting_pool, size=64)
    settings = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=(PARTY,), rules=())
    made = CardKit(renderer=CardRenderer(96, TZ), ha=Ha(connected=False), images=None, tiles=None,
                   clock=FakeClock(T0), settings=lambda: settings, key_env=None, environ={},
                   event=event if wired else None)
    return made, event, stills


SPEC = EventSpec(name="Robin", player="media_player.den")


def test_feed_builds_an_event_feed_for_an_event_card(monkeypatch):
    made, event, _ = event_kit(monkeypatch)
    feed = made.feed("party")
    assert isinstance(feed, FakeFeed)
    assert feed.args == ("party", SPEC, event, made.clock, made.pool)


def test_an_unwired_event_card_has_no_feed(monkeypatch):
    with pytest.raises(LookupError):
        event_kit(monkeypatch, wired=False)[0].feed("party")


async def test_an_event_preview_shows_the_current_song_without_home_assistant(monkeypatch):
    made, _, stills = event_kit(monkeypatch)
    image = await made.preview("party")
    assert image.size == (64, 64)
    assert stills == [(SPEC, Song(title="live media_player.den"), 64)]


async def test_an_event_replay_shows_no_song(monkeypatch):
    made, _, stills = event_kit(monkeypatch)
    await made.preview("party", view=Ha(connected=False), now=T0, skip_picture_fetch=True)
    assert stills == [(SPEC, None, 96)]


def test_an_event_card_never_has_a_header_clock():
    black = Image.new("RGB", (96, 96))

    class Blank:
        def render(self, *args, **kwargs):
            return RenderResult(black.copy(), None, ())

    renderer = headed(with_header(Blank(), TZ), PARTY)  # PARTY's own clock setting is on
    shown = renderer.render(PARTY.card, Ha(connected=False), T0, image=None, tile=fake_tile, map_tiles=KEYED,
                            api_key=None).image
    assert ImageChops.difference(shown, black).getbbox() is None
