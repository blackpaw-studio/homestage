"""The entity router: virtual domains go to their own source, everything else to Home Assistant."""

from types import MappingProxyType

from director.activities.board import ActivityBoard
from director.activities.model import Activity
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
