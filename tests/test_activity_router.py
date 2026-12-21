"""The entity router: virtual domains go to their own source, everything else to Home Assistant."""

from types import MappingProxyType

from director.activities.board import ActivityBoard
from director.activities.model import WEATHER_RAIN, Activity, is_virtual
from director.activities.router import EntityRouter
from director.activities.select import Selected
from director.ha import EntityData
from datetime import datetime, timezone

NOW = datetime(2026, 12, 14, 18, 0, tzinfo=timezone.utc)


def data(state="on", **attributes) -> EntityData:
    return EntityData(state, MappingProxyType(attributes))


class Source:
    """A listenable entity source: HA or a virtual one."""

    def __init__(self, **entities: EntityData) -> None:
        self.data = {k.replace("__", "."): v for k, v in entities.items()}
        self.listeners: list = []

    def entity(self, entity_id):
        return self.data.get(entity_id)

    def add_listener(self, listener):
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener) if listener in self.listeners else None

    def fire(self) -> None:
        for listener in list(self.listeners):
            listener()


def test_a_virtual_domain_is_answered_by_its_source_and_everything_else_by_ha():
    ha = Source(sensor__x=data("1"), nws__other=data("leak"))
    nws = Source(nws__alerts=data("2"))
    router = EntityRouter(ha, {"nws": nws})
    assert router.entity("nws.alerts").state == "2"
    assert router.entity("sensor.x").state == "1"


def test_an_unknown_id_in_a_virtual_domain_is_none_and_never_reaches_ha():
    ha = Source(nws__other=data("leak"))
    router = EntityRouter(ha, {"nws": Source(nws__alerts=data("2"))})
    assert router.entity("nws.other") is None


def test_a_listener_hears_both_sources_until_removed():
    ha, nws = Source(), Source()
    heard = []
    remove = EntityRouter(ha, {"nws": nws}).add_listener(lambda: heard.append(1))
    ha.fire()
    nws.fire()
    assert len(heard) == 2
    remove()
    ha.fire()
    nws.fire()
    assert len(heard) == 2 and ha.listeners == [] and nws.listeners == []


def test_the_board_over_a_router_selects_on_a_virtual_entity_and_wakes_on_its_changes():
    nws = Source(nws__alerts=data("1", alerts=[{"id": "a", "event": "Wind Advisory", "severity": "Severe",
                                                "headline": None, "onset": None, "ends": None, "sent": None}]))
    router = EntityRouter(Source(), {"nws": nws})
    activity = Activity(id="weather-alerts", name="Weather alerts", enabled=True, entity="nws.alerts",
                        template={"type": "alert"})
    board = ActivityBoard(lambda: (activity,), router)
    heard = []
    board.add_listener(lambda: heard.append(1))
    nws.fire()
    assert heard == [1]
    got = board.select(NOW, {"alert"})
    assert isinstance(got, Selected) and got.activity is activity


def test_weather_rain_is_virtual_by_exact_id_while_other_weather_entities_stay_with_ha():
    ha = Source(weather__home=data("sunny"), weather__rain=data("leak"))
    rain = Source(weather__rain=data("0.4"))
    router = EntityRouter(ha, {WEATHER_RAIN: rain})
    assert router.entity("weather.rain").state == "0.4"
    assert router.entity("weather.home").state == "sunny"


def test_an_exact_id_source_is_heard_by_listeners():
    ha, rain = Source(), Source()
    heard = []
    EntityRouter(ha, {WEATHER_RAIN: rain}).add_listener(lambda: heard.append(1))
    rain.fire()
    assert heard == [1]


def test_nws_stays_a_reserved_domain_next_to_an_exact_id_source():
    router = EntityRouter(Source(nws__other=data("leak")), {"nws": Source(), WEATHER_RAIN: Source()})
    assert router.entity("nws.other") is None


def test_is_virtual_matches_reserved_domains_and_exact_ids_only():
    assert is_virtual("nws.alerts") and is_virtual("nws.anything") and is_virtual(WEATHER_RAIN)
    assert not is_virtual("weather.home") and not is_virtual("sensor.x")


def test_a_built_in_team_is_answered_by_the_sports_source_and_never_by_ha():
    ha = Source(sports__nba_18=data("leak"))
    sports = Source(sports__nba_18=data("IN"))
    router = EntityRouter(ha, {"sports": sports})
    assert router.entity("sports.nba_18").state == "IN"
    assert router.entity("sports.nba_99") is None  # unknown in a virtual domain: unavailable, HA never asked


def test_is_virtual_covers_every_built_in_team_but_no_ha_entity():
    assert is_virtual("sports.nba_18") and is_virtual("sports.wnba_5")
    assert not is_virtual("sensor.sports_nba_18")


def test_a_routed_view_serves_virtual_entities_and_carries_ha_s_link_state_and_home():
    from director.activities.router import RoutedHa

    class Ha(Source):
        connected, home = False, (1.0, 2.0)

    agenda = Source(agenda__today=data("2"))
    view = RoutedHa(Ha(sensor__x=data("1")), {"agenda.today": agenda})
    assert view.entity("agenda.today").state == "2" and view.entity("sensor.x").state == "1"
    assert view.connected is False and view.home == (1.0, 2.0)
    heard = []
    view.add_listener(lambda: heard.append(1))
    agenda.fire()
    assert heard == [1]  # a card feed re-renders when the virtual entity changes
