"""CardReplay: a saved card rendered as it looked at a past instant, from recorded history."""

from datetime import datetime, timedelta, timezone

import pytest
from zoneinfo import ZoneInfo
from PIL import Image

from director.card.history import HistoryCache
from director.card.render import CardRenderer
from director.card.replay import (
    CardReplay,
    HistoryHaView,
    NotACard,
    ReplayBoundsError,
    ceil_ms,
    validate_at,
    validate_range,
)
from director.card.service import CardKit
from director.config import RetryConfig
from director.ha import HaUnavailable, HistoryRecord
from director.map_tiles import MapTiles
from director.rules import CardSource, Rule, StreamSource
from director.settings import EffectiveSettings
from tests.card_scenes import DELIVERY, HOME, TZ, FakeHaView, fake_tile
from tests.fakes import FakeClock
from tests.render_fakes import inline_counting_pool

T = datetime(2026, 12, 6, 0, 30, tzinfo=timezone.utc)  # 7:30 PM in New York
NOW = T + timedelta(days=3)
TILES = MapTiles("https://t.example/{z}/{x}/{y}.png", "© T")
CARD = CardSource(id="delivery", name="Delivery", kind="card", card=DELIVERY)
CAM = StreamSource(id="cam", name="Cam", url="https://cam.example/x.m3u8")
STATUS = "sensor.delivery_status"
RULE = Rule.model_validate({"id": "r", "name": "Dashbird", "enabled": True, "source_id": "delivery",
                            "trigger": {"type": "ha_state", "entity_id": STATUS, "match": {"equals": "on"},
                                        "hold_after_min": 0, "max_min": None}})


def rec(minutes: float, state: str, **attrs) -> HistoryRecord:
    return HistoryRecord(T + timedelta(minutes=minutes), state, attrs)


HISTORY = {
    "sensor.order_pin": (rec(-60, "4471"),),
    "sensor.order_eta": (rec(-60, (T + timedelta(minutes=12)).isoformat(), device_class="timestamp"),),
    "sensor.order_status": (rec(-60, "Placed"), rec(10, "Picked up")),
    "sensor.order_note": (),
    "device_tracker.courier": (rec(-60, "not_home", latitude=41.0436, longitude=-122.4188),
                               rec(10, "not_home", latitude=41.023691, longitude=-122.4288)),
    STATUS: (rec(-30, "on"), rec(20, "off")),
}


class FakeHistory:
    def __init__(self, records=None) -> None:
        self.records = HISTORY if records is None else records
        self.calls = []

    async def history(self, entity_ids, start, end, *, attributes, timeout=None):
        self.calls.append((tuple(entity_ids), attributes))
        return {e: tuple(r for r in self.records.get(e, ()) if r.at < end) for e in entity_ids}


class Tiles:
    def __init__(self):
        self.fetched = 0

    def cached(self, template, z, x, y, key):
        return fake_tile(z, x, y)

    async def get(self, template, z, x, y, key):
        self.fetched += 1
        return fake_tile(z, x, y)


class Images:
    def __init__(self):
        self.calls = 0

    async def get(self, entity_id, state_key):
        self.calls += 1
        return Image.new("RGB", (8, 8))


class SpyRenderer:
    def __init__(self, inner):
        self.inner, self.results = inner, []

    def render(self, *args, **kwargs):
        self.results.append(self.inner.render(*args, **kwargs))
        return self.results[-1]


class Ha(FakeHaView):
    def add_listener(self, listener):
        return lambda: None


class Env:
    def __init__(self, ha=None, records=None, rules=(RULE,), card=CARD, renderer=None, zone=TZ,
                 pool=None) -> None:
        self.zone = zone  # tests reassign it to move the home
        self.clock = FakeClock(NOW)
        self.history = FakeHistory(records)
        self.tiles, self.images = Tiles(), Images()
        self.renderer = SpyRenderer(renderer or CardRenderer(96, TZ))
        # Live HA state differs from history on purpose: replay must never read it.
        live = Ha(home=HOME, entities={})
        self.ha = ha if ha is not None else live
        settings = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=(CAM, card), rules=tuple(rules),
                                     map_tiles=TILES)
        self.pool = pool if pool is not None else inline_counting_pool()
        kit = CardKit(renderer=self.renderer, ha=self.ha, images=self.images, tiles=self.tiles, clock=self.clock,
                      settings=lambda: settings, key_env=None, environ={}, pool=self.pool)
        self.replay = CardReplay(kit, HistoryCache(self.history, self.clock), self.clock, lambda: self.zone)

    @property
    def content(self):
        return self.renderer.results[-1].content


@pytest.fixture
def env():
    return Env()


# ---- validate_at ----------------------------------------------------------------------------------


def test_validate_at_accepts_a_past_instant_and_returns_it_with_its_offset():
    assert validate_at("2026-12-05T19:30:00-05:00", NOW) == datetime(2026, 12, 6, 0, 30, tzinfo=timezone.utc)


def test_validate_at_30_day_boundary_is_inclusive():
    edge = NOW - timedelta(days=30)
    assert validate_at(edge.isoformat(), NOW) == edge
    with pytest.raises(ReplayBoundsError) as err:
        validate_at((edge - timedelta(seconds=1)).isoformat(), NOW)
    assert err.value.code == "at_too_old"


@pytest.mark.parametrize("raw", [NOW.isoformat(), (NOW + timedelta(hours=1)).isoformat()])
def test_validate_at_rejects_now_and_the_future(raw):
    with pytest.raises(ReplayBoundsError) as err:
        validate_at(raw, NOW)
    assert err.value.code == "at_future"


@pytest.mark.parametrize("raw", ["2026-12-05T19:30:00", "yesterday", "", "2026-13-45T00:00:00Z"])
def test_validate_at_rejects_naive_and_unparseable_times(raw):
    with pytest.raises(ReplayBoundsError) as err:
        validate_at(raw, NOW)
    assert err.value.code == "at_invalid"


def test_validate_range_accepts_up_to_24_hours_and_clamps_a_future_end():
    start = NOW - timedelta(hours=30)
    assert validate_range(start.isoformat(), (start + timedelta(hours=24)).isoformat(), NOW) == (
        start, start + timedelta(hours=24))
    late = NOW - timedelta(hours=2)
    assert validate_range(late.isoformat(), (NOW + timedelta(hours=5)).isoformat(), NOW) == (late, NOW)


@pytest.mark.parametrize("start,end,code", [
    (NOW - timedelta(hours=2), NOW - timedelta(hours=3), "range_reversed"),
    (NOW - timedelta(hours=30), NOW - timedelta(hours=5), "range_too_long"),
    (NOW - timedelta(days=31), NOW - timedelta(days=30), "at_too_old"),
    (NOW + timedelta(hours=1), NOW + timedelta(hours=2), "at_future"),
])
def test_validate_range_rejects_bad_ranges(start, end, code):
    with pytest.raises(ReplayBoundsError) as err:
        validate_range(start.isoformat(), end.isoformat(), NOW)
    assert err.value.code == code


def test_validate_range_rejects_unparseable_ends():
    with pytest.raises(ReplayBoundsError) as err:
        validate_range((NOW - timedelta(hours=1)).isoformat(), "later", NOW)
    assert err.value.code == "at_invalid"


def test_the_replay_tag_reads_the_weekday_and_clock_time_in_the_directors_zone():
    from director.card.replay_paint import replay_label
    assert replay_label(datetime(2026, 12, 5, 23, 52, tzinfo=timezone.utc), TZ) == "Replay · Sat 6:52 PM"


async def test_the_replay_tag_follows_a_zone_change():
    env = Env()
    before = await env.replay.frame("delivery", T)
    env.zone = ZoneInfo("America/Denver")
    after = await env.replay.frame("delivery", T)
    reference = await Env(zone=ZoneInfo("America/Denver")).replay.frame("delivery", T)
    assert after.tobytes() != before.tobytes()
    assert after.tobytes() == reference.tobytes()


async def test_replay_tag_on_pool(env):
    await env.replay.frame("delivery", T)
    assert env.pool.submitted == ["preview", "preview"]  # the frame, then its tag


def test_the_replay_tag_paints_a_copy_and_leaves_the_frame_alone():
    from director.card.replay_paint import replay_tag
    frame = Image.new("RGB", (256, 256), (11, 11, 13))
    tagged = replay_tag(frame, T, TZ)
    assert tagged.getbbox() is not None and tagged.tobytes() != frame.tobytes()
    assert frame.tobytes() == Image.new("RGB", (256, 256), (11, 11, 13)).tobytes()
    assert tagged.getpixel((255, 0)) == (11, 11, 13)  # the far corner is untouched


# ---- the frame ------------------------------------------------------------------------------------


async def test_a_frame_shows_each_entity_as_recorded_at_t(env):
    await env.replay.frame("delivery", T + timedelta(minutes=15))
    values = {f.label: f.value for f in env.content.fields}
    assert values["Status"] == "Picked up" and values["PIN"] == "4471"


async def test_a_frame_before_a_change_shows_the_earlier_state(env):
    await env.replay.frame("delivery", T + timedelta(minutes=5))
    assert {f.label: f.value for f in env.content.fields}["Status"] == "Placed"


async def test_a_field_with_no_record_at_t_is_hidden(env):
    await env.replay.frame("delivery", T - timedelta(minutes=90))  # before every record
    assert all(f.value is None for f in env.content.fields)
    assert not env.content.map


async def test_relative_times_are_relative_to_t_not_to_the_present(env):
    await env.replay.frame("delivery", T)
    eta = {f.label: f.value for f in env.content.fields}["Arrives"]
    assert eta == "7:42 PM · in 12 min"


async def test_the_map_uses_the_recorded_position_and_the_configured_home(env):
    await env.replay.frame("delivery", T + timedelta(minutes=15))
    assert env.content.map
    assert not env.renderer.results[-1].missing_tiles


async def test_home_comes_from_ha_and_now_is_t_never_the_clock():
    seen = []

    class Capture:
        def render(self, card, ha, now, **kw):
            seen.append((ha.home, now))
            return CardRenderer(96, TZ).render(card, ha, now, **kw)

    env = Env(renderer=Capture())
    await env.replay.frame("delivery", T)
    assert seen[-1] == (HOME, T)


async def test_an_image_entity_gives_the_photo_layout_without_fetching_a_picture(env):
    await env.replay.frame("delivery", T)
    assert env.content.image is True
    assert env.images.calls == 0


async def test_a_card_without_an_image_entity_has_no_photo_slot():
    plain = CardSource(id="delivery", name="Delivery", kind="card",
                       card=DELIVERY.model_copy(update={"image_entity": None}))
    env = Env(card=plain)
    await env.replay.frame("delivery", T)
    assert env.content.image is False


async def test_the_frame_is_returned_as_an_image_of_the_renderer_size(env):
    image = await env.replay.frame("delivery", T)
    assert image.size == (96, 96)


async def test_a_second_frame_in_the_same_hour_reads_history_from_the_cache(env):
    await env.replay.frame("delivery", T + timedelta(minutes=1))
    await env.replay.frame("delivery", T + timedelta(minutes=2))
    assert len(env.history.calls) == 1


async def test_the_image_entity_is_not_asked_of_history(env):
    await env.replay.frame("delivery", T)
    assert "image.courier" not in env.history.calls[0][0]


async def test_a_disconnected_ha_raises_unavailable():
    env = Env(ha=Ha(connected=False))
    with pytest.raises(HaUnavailable):
        await env.replay.frame("delivery", T)
    with pytest.raises(HaUnavailable):
        await env.replay.moments("delivery")
    with pytest.raises(HaUnavailable):
        await env.replay.changes("delivery", T, T + timedelta(hours=1))


async def test_an_unknown_source_and_a_stream_source_are_told_apart(env):
    with pytest.raises(LookupError) as unknown:
        await env.replay.frame("nope", T)
    assert not isinstance(unknown.value, NotACard)
    with pytest.raises(NotACard):
        await env.replay.frame("cam", T)


# ---- moments and changes --------------------------------------------------------------------------


async def test_moments_come_from_the_rules_triggers_over_recorded_states(env):
    got = await env.replay.moments("delivery")
    assert [(m.rule_id, m.rule_name, m.start, m.end) for m in got.moments] == [
        ("r", "Dashbird", T - timedelta(minutes=30), T + timedelta(minutes=20))]
    assert env.history.calls == [((STATUS,), False)]  # only the trigger entity, states only


async def test_retention_start_is_the_earliest_trigger_record_clamped_to_the_window(env):
    got = await env.replay.moments("delivery")
    assert got.retention_start == T - timedelta(minutes=30)
    old = Env(records={STATUS: (HistoryRecord(NOW - timedelta(days=90), "off", {}),)})
    assert (await old.replay.moments("delivery")).retention_start == NOW - timedelta(days=30)


async def test_a_card_no_ha_rule_references_has_no_moments_and_no_fetch():
    env = Env(rules=())
    got = await env.replay.moments("delivery")
    assert got.moments == () and got.retention_start is None
    assert env.history.calls == []


async def test_changes_list_the_instants_any_referenced_entity_changed(env):
    got = await env.replay.changes("delivery", T - timedelta(minutes=30), T + timedelta(minutes=30))
    assert got == (T + timedelta(minutes=10),)


def test_ceil_ms_rounds_up_to_the_next_millisecond_and_keeps_whole_milliseconds():
    base = datetime(2026, 12, 6, 0, 30, tzinfo=timezone.utc)
    assert ceil_ms(base.replace(microsecond=123)) == base.replace(microsecond=1000)
    assert ceil_ms(base.replace(microsecond=999_999)) == base + timedelta(seconds=1)
    assert ceil_ms(base.replace(microsecond=5000)) == base.replace(microsecond=5000)
    assert ceil_ms(base) == base


def test_the_replay_tag_starts_at_the_cards_content_margin_and_sits_inside_the_bottom_margin():
    from PIL import ImageChops

    from director.card.layout import DESIGN, MAP
    from director.card.replay_paint import replay_tag

    size = 1088
    blank = Image.new("RGB", (size, size), (11, 11, 13))
    left, top, right, bottom = ImageChops.difference(replay_tag(blank, T, TZ), blank).getbbox()
    margin_px = MAP.margin * size / DESIGN  # the map card's content margin, in pixels
    assert left == round(margin_px)
    assert top >= size - margin_px and bottom <= size


# ---- a recorded delivery order -------------------------------------------------------

import json  # noqa: E402
import math  # noqa: E402
from pathlib import Path  # noqa: E402

from director.card.camera import FRAME, project, target_camera  # noqa: E402
from director.card.delivery_render import scrim_mask  # noqa: E402
from tests.card_scenes import D_HOME, DELIVERY_APP, ent  # noqa: E402

ORDER = json.loads((Path(__file__).parent / "fixtures/cards/order-sample.json").read_text())
BEARING = math.radians(200)  # synthetic: the courier comes from the south-south-west of a synthetic home
M_PER_DEG = 111_195.0
REPLAY_SIZE = 544
GOLD = (255, 181, 71)


def placed(metres: float) -> tuple[float, float]:
    return (D_HOME[0] + metres * math.cos(BEARING) / M_PER_DEG,
            D_HOME[1] + metres * math.sin(BEARING) / (M_PER_DEG * math.cos(math.radians(D_HOME[0]))))


def order_records() -> dict[str, tuple[HistoryRecord, ...]]:
    def series(rows, **attrs):
        return tuple(HistoryRecord(datetime.fromisoformat(t), s, attrs) for t, s in rows)

    tracker = tuple(
        HistoryRecord(datetime.fromisoformat(t), "not_home",
                      {"latitude": placed(d)[0], "longitude": placed(d)[1]} if d is not None else {})
        for t, d in ORDER["courier_m"])
    return {"sensor.delivery_order_status": series(ORDER["status"], device_class="enum"),
            "sensor.delivery_eta": series(ORDER["eta"], device_class="timestamp"),
            "sensor.delivery_restaurant": series(ORDER["restaurant"]),
            "sensor.delivery_dropoff_pin": series(ORDER["pin"]),
            "device_tracker.delivery_courier": tracker}


def courier_at(at: datetime) -> tuple[float, float]:
    last = [d for t, d in ORDER["courier_m"] if datetime.fromisoformat(t) <= at and d is not None][-1]
    return placed(last)


def gold_core(image, cx, cy, door, r=6):
    xs, ys = [], []
    for y in range(int(cy) - r, int(cy) + r):
        m = scrim_mask(REPLAY_SIZE, door).getpixel((0, y)) / 255
        want = tuple(c * (1 - m) + b * m for c, b in zip(GOLD, (11, 11, 13)))
        for x in range(int(cx) - r, int(cx) + r):
            if all(abs(a - b) <= 2 for a, b in zip(image.getpixel((x, y)), want)):
                xs.append(x + 0.5)
                ys.append(y + 0.5)
    assert xs, "no courier core"
    return sum(xs) / len(xs), sum(ys) / len(ys)


@pytest.mark.parametrize("at,phase", [
    ("2026-11-21T23:45:00+00:00", "preparing"),  # heading_to_store, courier 3.4 km out
    ("2026-11-22T00:12:00+00:00", "on_the_way"),  # out_for_delivery, 2.4 km
    ("2026-11-22T00:23:00+00:00", "nearby"),  # out_for_delivery, 740 m: distance alone
    ("2026-11-22T00:25:20+00:00", "at_door"),  # out_for_delivery, 95 m: distance alone
])
async def test_a_recorded_order_replays_its_phase_and_courier_position(at, phase):
    card = CardSource(id="delivery", name="Delivery", kind="card", card=DELIVERY_APP)
    env = Env(ha=Ha(home=D_HOME, entities={}), records=order_records(), rules=(), card=card,
              renderer=CardRenderer(REPLAY_SIZE, TZ))
    moment = datetime.fromisoformat(at)
    await env.replay.frame("delivery", moment)
    result = env.renderer.results[-1]
    assert result.content.phase == phase
    courier = courier_at(moment)
    assert result.motion.camera == target_camera(phase, [D_HOME, courier])
    assert result.motion.fade is None and result.animating is False
    k = REPLAY_SIZE / FRAME
    x, y = project(result.motion.camera, courier)
    gx, gy = gold_core(result.image, x * k, y * k, door=phase == "at_door")
    assert abs(gx - x * k) <= 1 and abs(gy - y * k) <= 1
