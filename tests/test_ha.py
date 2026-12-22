"""HaClient against a scripted HA websocket server: auth, states, events, resubscribe, reconnect."""

import asyncio
import logging
from datetime import datetime, timezone

import aiohttp
import pytest

from director.ha import HEALTHY_AFTER_S, HaClient, HaUnavailable
from tests.fake_ha import TOKEN, FakeHa, state, until
from tests.fakes import FakeClock

T0 = datetime(2026, 12, 5, 20, 0, tzinfo=timezone.utc)
NOISE = "binary_sensor.nursery_noise"
TEMP = "sensor.office_temp"
COURIER = "device_tracker.courier"


class RecordingClock(FakeClock):
    def __init__(self) -> None:
        super().__init__(T0)
        self.sleeps: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        await super().sleep(seconds)


class Env:
    def __init__(self, fake, server, session, clock) -> None:
        self.fake, self.clock, self.changes = fake, clock, 0
        self.fail_connects = 0
        self.url = str(server.make_url("/api/websocket"))

        async def connect(url):
            if self.fail_connects:
                self.fail_connects -= 1
                raise aiohttp.ClientConnectionError("connection refused")
            return await session.ws_connect(url)

        def on_change():
            self.changes += 1

        self.entity_changes: list[tuple] = []
        self.client = HaClient(self.url, TOKEN, connect, clock, on_change,
                               on_entity_change=lambda *args: self.entity_changes.append(args))
        self.task: asyncio.Task | None = None

    def start(self, entities=(NOISE,)):
        self.client.set_entities(entities)
        self.task = asyncio.create_task(self.client.run())

    async def connected(self):
        await until(lambda: self.client.connected)


@pytest.fixture
async def env(aiohttp_server):
    fake = FakeHa([state(NOISE, "off", "Nursery noise"), state(TEMP, "21.5", "Office temperature"),
                   state("light.kitchen", "on"),
                   state(COURIER, "not_home", "Courier", latitude=41.013737, longitude=-122.4188, gps_accuracy=12)])
    server = await aiohttp_server(fake.app())
    session = aiohttp.ClientSession()
    e = Env(fake, server, session, RecordingClock())
    yield e
    if e.task is not None:
        e.task.cancel()
        await asyncio.gather(e.task, return_exceptions=True)
    await session.close()


async def test_auth_sends_the_token_then_loads_states_and_subscribes(env):
    env.start()
    await env.connected()
    assert env.fake.sent("auth") == [{"type": "auth", "access_token": TOKEN}]
    assert len(env.fake.sent("get_states")) == 1
    assert env.fake.sent("subscribe_entities")[0]["entity_ids"] == [NOISE]
    assert env.client.states() == {NOISE: "off"}
    assert env.client.status == "connected"
    assert env.changes >= 1


async def test_a_change_event_updates_state_and_notifies(env):
    env.start()
    await env.connected()
    before = env.changes
    await env.fake.change(NOISE, "on")
    await until(lambda: env.client.states().get(NOISE) == "on")
    assert env.changes == before + 1


async def test_a_removed_entity_becomes_unknown(env):
    env.start()
    await env.connected()
    await env.fake.remove(NOISE)
    await until(lambda: NOISE not in env.client.states())


async def test_set_entities_unsubscribes_then_subscribes_the_new_set(env):
    env.start()
    await env.connected()
    env.client.set_entities([NOISE, TEMP])
    await until(lambda: len(env.fake.sent("subscribe_entities")) == 2)
    first, second = env.fake.sent("subscribe_entities")
    (unsub,) = env.fake.sent("unsubscribe_events")
    assert unsub["subscription"] == first["id"]
    assert sorted(second["entity_ids"]) == [NOISE, TEMP]
    await until(lambda: env.client.states() == {NOISE: "off", TEMP: "21.5"})
    await env.fake.change(TEMP, "25")
    await until(lambda: env.client.states()[TEMP] == "25")


async def test_set_entities_with_the_same_set_sends_nothing(env):
    env.start()
    await env.connected()
    env.client.set_entities([NOISE])
    await asyncio.sleep(0)
    await env.fake.change(NOISE, "on")  # a round trip, so a stray subscribe would have arrived
    await until(lambda: env.client.states().get(NOISE) == "on")
    assert len(env.fake.sent("subscribe_entities")) == 1


async def test_no_entities_means_no_subscription(env):
    env.start(entities=())
    await env.connected()
    assert env.fake.sent("subscribe_entities") == []
    assert env.client.states() == {}


async def test_drop_makes_every_state_unknown_then_backs_off_1_2_4_before_reconnecting(env):
    env.start()
    await env.connected()
    before = env.changes
    env.fail_connects = 2
    await env.fake.drop()
    await until(lambda: not env.client.connected)
    assert env.client.states() == {} and env.client.status == "disconnected"
    assert env.changes == before + 1
    for delay in (1, 2, 4):
        await until(lambda: len(env.clock.sleeps) >= 1)
        assert env.clock.sleeps.pop(0) == delay
        await env.clock.advance(delay)
    await env.connected()
    assert env.fake.connections == 2
    assert env.client.states() == {NOISE: "off"}


async def test_a_drop_during_the_initial_load_reconnects_instead_of_hanging(env):
    env.fake.answer_get_states = False
    env.start()
    await until(lambda: len(env.fake.sent("get_states")) == 1)
    env.fake.answer_get_states = True
    await env.fake.drop()
    await until(lambda: len(env.clock.sleeps) >= 1)
    assert env.clock.sleeps.pop(0) == 1
    await env.clock.advance(1)
    await env.connected()
    assert env.fake.connections == 2 and env.client.states() == {NOISE: "off"}


async def test_backoff_is_capped_at_60_seconds_and_resets_after_a_healthy_connection(env):
    env.fail_connects = 9
    env.start()
    seen = []
    while len(seen) < 9:
        await until(lambda: env.clock.sleeps)
        delay = env.clock.sleeps.pop(0)
        seen.append(delay)
        await env.clock.advance(delay)
    assert seen == [1, 2, 4, 8, 16, 32, 60, 60, 60]
    await env.connected()
    await env.clock.advance(HEALTHY_AFTER_S)
    await env.fake.drop()
    await until(lambda: env.clock.sleeps)
    assert env.clock.sleeps == [1]


async def test_auth_invalid_stays_disconnected_and_retries_at_the_ceiling(env, caplog):
    env.fake.reject_auth = True
    with caplog.at_level(logging.DEBUG):
        env.start()
        await until(lambda: env.clock.sleeps)
    assert not env.client.connected and env.client.status == "disconnected"
    assert env.clock.sleeps == [60]
    assert "rejected" in caplog.text
    assert TOKEN not in caplog.text


async def test_the_token_never_reaches_the_log(env, caplog):
    with caplog.at_level(logging.DEBUG):
        env.start()
        await env.connected()
        await env.fake.change(NOISE, "on")
        await env.fake.send_raw({"type": "garbage", "access_token": "x"})
        await env.fake.drop()
        await until(lambda: env.clock.sleeps)
    assert TOKEN not in caplog.text


async def test_malformed_messages_are_ignored(env):
    env.start()
    await env.connected()
    sub_id = env.fake.sent("subscribe_entities")[0]["id"]
    for bad in ([1, 2], {"type": "event"}, {"id": sub_id, "type": "event", "event": {"c": {NOISE: "x"}}},
                {"id": sub_id, "type": "event", "event": {"a": {NOISE: {"s": 5}}}}):
        await env.fake.send_raw(bad)
    await env.fake.change(NOISE, "on")
    await until(lambda: env.client.states().get(NOISE) == "on")
    assert env.client.connected


async def test_search_matches_id_or_name_case_insensitively(env):
    env.start()
    await env.connected()
    assert [e.entity_id for e in await env.client.search("NURSERY")] == [NOISE]
    assert [e.entity_id for e in await env.client.search("temperature")] == [TEMP]
    (hit,) = await env.client.search("kitchen")
    assert (hit.entity_id, hit.name, hit.state) == ("light.kitchen", "light.kitchen", "on")
    assert len(await env.client.search("")) == 4


async def test_search_filters_by_domain_before_the_limit(env):
    env.fake.states = [*(state(f"sensor.photo_{i:03}", "1") for i in range(80)), state("image.photo_courier", "t1")]
    env.start(entities=())
    await env.connected()
    assert [e.entity_id for e in await env.client.search("photo", domain="image")] == ["image.photo_courier"]
    assert await env.client.search("photo", domain="imag") == []


async def test_search_lists_each_entitys_attribute_names_a_card_field_can_read(env):
    env.fake.states = [state("device_tracker.courier", "not_home", "Courier", latitude=41.003783, courier_name="Marco",
                             **{"Bad Name": 1, "x" * 65: 2})]
    env.start(entities=())
    await env.connected()
    (hit,) = await env.client.search("courier")
    assert hit.attributes == ("courier_name", "friendly_name", "latitude")


async def test_search_caps_at_the_limit(env):
    env.fake.states = [state(f"sensor.s{i:03}", "1") for i in range(80)]
    env.start(entities=())
    await env.connected()
    assert len(await env.client.search("sensor")) == 50
    assert len(await env.client.search("sensor", limit=5)) == 5


async def test_search_refreshes_states_at_most_every_30_seconds(env):
    env.start()
    await env.connected()
    env.fake.states.append(state("sensor.new_one", "3"))
    assert await env.client.search("new_one") == []  # cache from connect is fresh
    await env.clock.advance(30)
    assert [e.entity_id for e in await env.client.search("new_one")] == ["sensor.new_one"]
    assert len(env.fake.sent("get_states")) == 2
    await env.client.search("new_one")
    assert len(env.fake.sent("get_states")) == 2


async def test_search_serves_the_cache_while_disconnected(env):
    env.start()
    await env.connected()
    env.fail_connects = 99
    await env.fake.drop()
    await until(lambda: not env.client.connected)
    await env.clock.advance(31)
    assert [e.entity_id for e in await env.client.search("nursery")] == [NOISE]


async def test_search_without_any_cache_is_unavailable(env):
    env.fail_connects = 99
    env.start()
    await until(lambda: env.clock.sleeps)
    with pytest.raises(HaUnavailable):
        await env.client.search("x")


async def test_a_slow_refresh_times_out_and_serves_the_cache(env):
    env.start()
    await env.connected()
    env.fake.answer_get_states = False
    await env.clock.advance(30)
    search = asyncio.create_task(env.client.search("nursery"))
    await until(lambda: len(env.fake.sent("get_states")) == 2)
    await env.clock.advance(5)
    assert [e.entity_id for e in await search] == [NOISE]


# ---- attributes, home and listeners (info cards) -----------------------------------------------


class Listened:
    def __init__(self, client) -> None:
        self.calls = 0
        self.remove = client.add_listener(self._hit)

    def _hit(self) -> None:
        self.calls += 1


async def test_entity_data_carries_state_and_attributes_from_the_initial_load(env):
    env.start(entities=(COURIER,))
    await env.connected()
    data = env.client.entity(COURIER)
    assert data.state == "not_home"
    assert (data.attributes["latitude"], data.attributes["longitude"]) == (41.013737, -122.4188)
    assert env.client.entity(TEMP) is None  # not tracked


async def test_an_attribute_only_change_updates_entity_and_fires_listeners_but_not_on_change(env):
    env.start(entities=(COURIER,))
    await env.connected()
    heard, before = Listened(env.client), env.changes
    await env.fake.change(COURIER, None, {"latitude": 41.023691})
    await until(lambda: env.client.entity(COURIER).attributes["latitude"] == 41.023691)
    assert heard.calls == 1 and env.changes == before
    assert env.client.entity(COURIER).attributes["longitude"] == -122.4188  # merged, not replaced
    assert env.client.entity(COURIER).state == "not_home"


async def test_a_state_change_fires_both_listeners_and_on_change(env):
    env.start(entities=(COURIER,))
    await env.connected()
    heard, before = Listened(env.client), env.changes
    await env.fake.change(COURIER, "home")
    await until(lambda: env.client.entity(COURIER).state == "home")
    assert heard.calls == 1 and env.changes == before + 1


async def test_last_changed_comes_from_the_initial_load_and_moves_only_with_the_state(env):
    env.fake.states.append({**state("sensor.garage", "closed"), "lc": 1_000.0})
    env.start(entities=("sensor.garage",))
    await env.connected()
    first = env.client.entity("sensor.garage").last_changed
    assert first == datetime.fromtimestamp(1_000.0, timezone.utc)
    await env.fake.change("sensor.garage", None, {"note": "x"}, lc=2_000.0)  # attributes alone: lu moves, lc not
    await until(lambda: env.client.entity("sensor.garage").attributes.get("note") == "x")
    assert env.client.entity("sensor.garage").last_changed == first
    await env.fake.change("sensor.garage", "open", lc=3_000.0)
    await until(lambda: env.client.entity("sensor.garage").state == "open")
    assert env.client.entity("sensor.garage").last_changed == datetime.fromtimestamp(3_000.0, timezone.utc)


async def test_an_attribute_removal_drops_the_key(env):
    env.start(entities=(COURIER,))
    await env.connected()
    await env.fake.change(COURIER, None, removed_attributes=["latitude", "longitude"])
    await until(lambda: "latitude" not in env.client.entity(COURIER).attributes)
    assert "longitude" not in env.client.entity(COURIER).attributes
    assert env.client.entity(COURIER).attributes["gps_accuracy"] == 12


async def test_entity_attributes_cannot_be_mutated_by_a_reader(env):
    env.start(entities=(COURIER,))
    await env.connected()
    with pytest.raises(TypeError):
        env.client.entity(COURIER).attributes["latitude"] = 0


async def test_home_comes_from_get_config(env):
    env.start()
    await env.connected()
    assert env.client.home == (41.004081, -122.4014)


async def test_home_time_zone_comes_from_get_config(env):
    env.start()
    await env.connected()
    assert env.client.home_time_zone == "America/Los_Angeles"


@pytest.mark.parametrize("zone", [None, "", "Mars/Base", 5, "../etc/passwd"])
async def test_home_time_zone_is_none_when_missing_or_unknown(env, zone):
    env.fake.config = {"latitude": 41.0, "longitude": -122.4, **({} if zone is None else {"time_zone": zone})}
    env.start()
    await env.connected()
    assert env.client.home == (41.0, -122.4) and env.client.home_time_zone is None


async def test_home_is_none_when_get_config_is_refused(env):
    env.fake.config = None
    env.start()
    await env.connected()
    assert env.client.home is None


@pytest.mark.parametrize("config", [{"latitude": "x", "longitude": 1}, {"latitude": 91.0, "longitude": 0.0}, {}])
async def test_home_is_none_when_get_config_has_no_usable_location(env, config):
    env.fake.config = config
    env.start()
    await env.connected()
    assert env.client.home is None


async def test_connect_and_disconnect_notify_listeners_and_disconnect_clears_data(env):
    heard = Listened(env.client)
    env.start(entities=(COURIER,))
    await env.connected()
    assert heard.calls == 1
    await env.fake.drop()
    await until(lambda: not env.client.connected)
    assert heard.calls == 2
    assert env.client.entity(COURIER) is None


async def test_a_removed_listener_is_not_called_and_a_failing_one_does_not_break_others(env):
    def boom() -> None:
        raise RuntimeError("listener bug")

    env.client.add_listener(boom)
    gone = Listened(env.client)
    gone.remove()
    heard = Listened(env.client)
    env.start(entities=(COURIER,))
    await env.connected()
    await env.fake.change(COURIER, None, {"latitude": 1.0})
    await until(lambda: env.client.entity(COURIER).attributes["latitude"] == 1.0)
    assert gone.calls == 0 and heard.calls == 2


async def test_null_ha_has_no_entities_home_or_events():
    from director.ha import NullHa

    null = NullHa()
    assert null.entity(COURIER) is None and null.home is None and null.home_time_zone is None
    null.add_listener(lambda: None)()


# ---- per-entity change hook (pop-up triggers) ---------------------------------------------------------------

BELL = "event.doorbell"


async def test_a_live_state_change_reports_the_entity_before_and_after_with_attributes(env):
    env.fake.states.append(state(BELL, "2026-12-15T10:00:00", event_type="ring"))
    env.start([BELL])
    await env.connected()
    await env.fake.change(BELL, "2026-12-15T10:05:00", {"event_type": "person"})
    await until(lambda: env.entity_changes)
    [(entity_id, before, after)] = env.entity_changes
    assert entity_id == BELL
    assert (before.state, before.attributes["event_type"]) == ("2026-12-15T10:00:00", "ring")
    assert (after.state, after.attributes["event_type"]) == ("2026-12-15T10:05:00", "person")


async def test_the_connect_snapshot_and_a_resubscribe_report_no_change(env):
    env.start([NOISE])
    await env.connected()
    env.client.set_entities([NOISE, TEMP])
    await until(lambda: env.fake.sent("subscribe_entities")[-1]["entity_ids"] == [NOISE, TEMP])
    await env.fake.change(TEMP, "22.0")  # a marker: once it lands, the snapshots before it have been handled
    await until(lambda: env.client.states().get(TEMP) == "22.0")
    assert [c[0] for c in env.entity_changes] == [TEMP]


async def test_a_drop_and_reconnect_reports_no_change(env):
    env.start([NOISE])
    await env.connected()
    await env.fake.drop()
    await until(lambda: not env.client.connected)
    await until(lambda: len(env.clock.sleeps) >= 1)
    await env.clock.advance(env.clock.sleeps.pop(0))
    await env.connected()
    await env.fake.change(NOISE, "on")
    await until(lambda: env.client.states().get(NOISE) == "on")
    assert [(c[0], c[1].state, c[2].state) for c in env.entity_changes] == [(NOISE, "off", "on")]


async def test_an_attribute_only_change_reports_nothing(env):
    env.start([NOISE])
    await env.connected()
    await env.fake.change(NOISE, None, {"level": 3})
    await env.fake.change(NOISE, "on")
    await until(lambda: env.client.states().get(NOISE) == "on")
    assert [(c[1].state, c[2].state) for c in env.entity_changes] == [("off", "on")]


async def test_a_failing_entity_change_callback_does_not_break_the_client(env):
    def boom(*_args):
        raise RuntimeError("boom")

    env.client._on_entity_change = boom
    env.start([NOISE])
    await env.connected()
    await env.fake.change(NOISE, "on")
    await until(lambda: env.client.states().get(NOISE) == "on")
    await env.fake.change(NOISE, "off")
    await until(lambda: env.client.states().get(NOISE) == "off")


async def test_search_lists_an_event_entitys_event_types_and_only_that_entitys(env):
    env.fake.states = [
        state(BELL, "2026-12-15T10:00:00", "Doorbell", event_types=["ring", "x" * 41, 7, "motion"]),
        state("sensor.doorbell_level", "1", "Doorbell level", event_types=["ring"]),
        state("event.plain", "2026-12-15T10:00:00", "Plain"),
    ]
    env.start(entities=())
    await env.connected()
    found = {e.entity_id: e for e in await env.client.search("")}
    assert found[BELL].event_types == ("ring", "motion")
    assert found["sensor.doorbell_level"].event_types is None
    assert found["event.plain"].event_types is None


async def test_event_types_are_capped_at_sixty_four(env):
    env.fake.states = [state(BELL, "t", "Doorbell", event_types=[f"t{n}" for n in range(100)])]
    env.start(entities=())
    await env.connected()
    (hit,) = await env.client.search("doorbell")
    assert hit.event_types == tuple(f"t{n}" for n in range(64))


async def test_search_lists_an_entitys_options_from_a_list_attribute(env):
    env.fake.states = [
        state("sensor.food_order_status", "out_for_delivery", "Order status",
              options=["in_the_works", "", "x" * 65, 7, "out_for_delivery"]),
        state("select.mode", "a", "Mode", options=["a", "b"]),
        state("sensor.text_options", "1", "Text options", options="a,b"),
        state("sensor.no_usable_options", "1", "No usable options", options=[3, ""]),
        state("sensor.plain", "1", "Plain"),
    ]
    env.start(entities=())
    await env.connected()
    found = {e.entity_id: e for e in await env.client.search("")}
    assert found["sensor.food_order_status"].options == ("in_the_works", "out_for_delivery")
    assert found["select.mode"].options == ("a", "b")
    assert found["sensor.text_options"].options is None
    assert found["sensor.no_usable_options"].options is None
    assert found["sensor.plain"].options is None


async def test_options_are_capped_at_thirty_two(env):
    env.fake.states = [state("sensor.many", "s0", "Many", options=[f"s{n}" for n in range(40)])]
    env.start(entities=())
    await env.connected()
    (hit,) = await env.client.search("many")
    assert hit.options == tuple(f"s{n}" for n in range(32))


# ---- unexpected failures never end reconnection -----------------------------------------------

HUGE = 10 ** 400  # valid JSON, but math on it raises OverflowError


async def reconnects(env, delay=1):
    await until(lambda: env.clock.sleeps)
    assert env.clock.sleeps.pop(0) == delay
    await env.clock.advance(delay)
    await env.connected()


async def test_a_malformed_reply_during_the_initial_load_backs_off_and_reconnects(env, caplog):
    good = env.fake.config
    env.fake.config = {"latitude": HUGE, "longitude": 0}
    env.start()
    await until(lambda: env.clock.sleeps)
    env.fake.config = good
    await reconnects(env)
    assert env.fake.connections == 2 and env.client.states() == {NOISE: "off"}
    assert "OverflowError" in caplog.text


async def test_a_malformed_event_backs_off_and_reconnects(env):
    env.start()
    await env.connected()
    subscription = env.fake.sent("subscribe_entities")[-1]["id"]
    await env.fake.send_raw({"id": subscription, "type": "event",
                             "event": {"c": {NOISE: {"+": {"s": "on", "lc": HUGE}}}}})
    await until(lambda: not env.client.connected)
    await reconnects(env)
    assert env.fake.connections == 2 and env.client.states() == {NOISE: "off"}


async def drop_and_reconnect(env, delay):
    env.clock.sleeps.clear()
    await env.fake.drop()
    await until(lambda: not env.client.connected)
    await reconnects(env, delay)


async def test_connections_that_keep_failing_soon_after_auth_keep_backing_off(env):
    env.start()
    await env.connected()
    for delay in (1, 2, 4, 8):
        await drop_and_reconnect(env, delay)


@pytest.mark.parametrize(("up_for", "delay"), [(HEALTHY_AFTER_S - 1, 2), (HEALTHY_AFTER_S, 1)],
                         ids=["not-long-enough", "healthy"])
async def test_only_a_sustained_connection_starts_the_backoff_over(env, up_for, delay):
    env.start()
    await env.connected()
    await drop_and_reconnect(env, 1)
    await env.clock.advance(up_for)
    await drop_and_reconnect(env, delay)
