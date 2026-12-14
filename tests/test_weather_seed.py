"""Seeding the default Rain activity: once, at the top (after Weather alerts), never beside an existing rain activity."""

import logging
from dataclasses import replace

from director.activities.model import WEATHER_RAIN, Activity
from director.nws.fetch import NwsReply
from director.nws.seed import seed_weather_alerts
from director.settings import MAX_ACTIVITIES, from_config
from director.settings_store import SettingsStore
from director.weather.seed import seed_rain
from tests.test_settings import make_cfg

CFG = make_cfg()


class Rig:
    def __init__(self, tmp_path, **changes) -> None:
        self.path = tmp_path / "settings.json"
        self.store = SettingsStore(self.path, CFG)
        if changes:
            self.store.save(self.store.version, replace(self.store.current(), **changes))
        self.saved = 0

    def seed(self) -> None:
        seed_rain(self.store, self._saved)

    def _saved(self) -> None:
        self.saved += 1

    def reloaded(self):
        return SettingsStore(self.path, CFG).current()


def mine(id="note", entity="sensor.x", template=None) -> Activity:
    return Activity(id=id, name=id.title(), enabled=True, entity=entity, template=template or {"type": "text", "title": "T"})


def alerts() -> Activity:
    return mine("weather-alerts", "nws.alerts", {"type": "alert"})


def names(rig: Rig) -> list[str]:
    return [a.id for a in rig.store.current().activities]


def test_an_empty_list_gets_the_built_in_rain_activity_and_the_flag_once(tmp_path):
    rig = Rig(tmp_path)
    rig.seed()
    [added] = rig.store.current().activities
    assert (added.name, added.enabled, added.entity, added.template.type, added.template.attribute) == (
        "Rain", True, WEATHER_RAIN, "rain", "forecast")
    assert rig.store.current().rain_seeded and rig.saved == 1
    assert rig.reloaded().activities == rig.store.current().activities and rig.reloaded().rain_seeded


def test_it_goes_first_so_selection_shows_it_ahead_of_existing_activities(tmp_path):
    rig = Rig(tmp_path, activities=(mine(),))
    rig.seed()
    assert names(rig) == ["rain", "note"]


def test_it_goes_after_a_weather_alerts_activity(tmp_path):
    rig = Rig(tmp_path, activities=(alerts(), mine()))
    rig.seed()
    assert names(rig) == ["weather-alerts", "rain", "note"]


def test_an_existing_rain_activity_means_no_seed_but_the_flag_is_set(tmp_path):
    ha_rain = mine("my-rain", "sensor.rain_forecast", {"type": "rain"})
    rig = Rig(tmp_path, activities=(ha_rain,))
    rig.seed()
    assert rig.store.current().activities == (ha_rain,) and rig.store.current().rain_seeded and rig.saved == 1


def test_the_next_start_is_a_no_op_and_a_deleted_rain_activity_stays_deleted(tmp_path):
    rig = Rig(tmp_path)
    rig.seed()
    rig.store.save(rig.store.version, replace(rig.store.current(), activities=()))
    saved = rig.saved
    rig.seed()
    assert rig.store.current().activities == () and rig.saved == saved


def test_a_read_only_store_is_never_written(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="director.weather.seed")
    content = "{not json"
    (tmp_path / "settings.json").write_text(content)
    rig = Rig(tmp_path)
    rig.seed()
    assert (tmp_path / "settings.json").read_text() == content and rig.saved == 0


def test_a_full_list_gets_the_flag_and_a_warning_but_no_activity(tmp_path, caplog):
    caplog.set_level(logging.WARNING, logger="director.weather.seed")
    full = tuple(mine(f"a{i}") for i in range(MAX_ACTIVITIES))
    rig = Rig(tmp_path, activities=full)
    rig.seed()
    assert rig.store.current().activities == full and rig.store.current().rain_seeded
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


def test_an_id_clash_gets_a_unique_slug(tmp_path):
    rig = Rig(tmp_path, activities=(mine("rain"),))
    rig.seed()
    assert names(rig) == ["rain-2", "rain"]


async def test_weather_alerts_seeded_after_the_rain_still_ends_up_ahead_of_it(tmp_path):
    rig = Rig(tmp_path)
    rig.seed()

    async def covered(url):
        return NwsReply(200, b"{}")

    await seed_weather_alerts(rig.store, covered, "https://example.test/points", rig._saved)
    assert names(rig) == ["weather-alerts", "rain"]


def test_the_flag_survives_a_save_that_does_not_mention_it(tmp_path):
    from tests.test_settings import CROP, check, raw, source

    rig = Rig(tmp_path)
    rig.seed()
    kept = check(raw(sources=[source("camera", crop=dict(CROP))]), current=rig.store.current())
    assert kept.rain_seeded
