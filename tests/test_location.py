"""effective_location and the live location provider."""

from dataclasses import replace

from director.config import LocationConfig
from director.location import effective_location
from director.settings import from_config
from tests.test_settings import make_cfg

CFG = make_cfg()
OVERRIDE = LocationConfig(lat=41.2, lon=-122.6, tz="America/Denver")


def test_the_yaml_location_is_the_default():
    assert effective_location(CFG, from_config(CFG)) == CFG.location


def test_a_settings_override_wins_over_the_yaml():
    assert effective_location(CFG, replace(from_config(CFG), location=OVERRIDE)) == OVERRIDE


class Store:
    def __init__(self):
        self.settings = from_config(CFG)

    def current(self):
        return self.settings

    def save(self, **changes):
        self.settings = replace(self.settings, **changes)


def make_live():
    from director.location import LiveLocation

    store = Store()
    return store, LiveLocation(CFG.location, store.current)


def test_the_live_location_follows_the_settings_store():
    store, live = make_live()
    assert live() == CFG.location
    store.save(location=OVERRIDE)
    assert live() == OVERRIDE
    store.save(location=None)
    assert live() == CFG.location


def test_listeners_hear_each_real_change_once_and_not_a_save_that_leaves_it_alone():
    store, live = make_live()
    heard = []
    live.add_listener(lambda: heard.append(live()))
    live.refresh()  # nothing changed yet
    store.save(location=OVERRIDE)
    live.refresh()
    live.refresh()
    store.save(enabled=False)  # another section
    live.refresh()
    assert heard == [OVERRIDE]
    store.save(location=None)
    live.refresh()
    assert heard == [OVERRIDE, CFG.location]


def test_a_removed_listener_is_not_called():
    store, live = make_live()
    heard = []
    remove = live.add_listener(lambda: heard.append(1))
    remove()
    store.save(location=OVERRIDE)
    live.refresh()
    assert heard == []


def test_a_failing_listener_does_not_stop_the_others(caplog):
    store, live = make_live()
    heard = []

    def boom():
        raise RuntimeError("bad")

    live.add_listener(boom)
    live.add_listener(lambda: heard.append(1))
    store.save(location=OVERRIDE)
    live.refresh()
    assert heard == [1]
    assert "bad" in caplog.text
