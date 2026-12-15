"""Seeding the default Weather alerts activity: once, only where the NWS covers the home point."""

import logging
from dataclasses import replace

from director.activities.model import Activity
from director.nws.fetch import NwsFetchFailed, NwsReply, coverage
from director.nws.seed import seed_weather_alerts
from director.settings import MAX_ACTIVITIES, from_config
from director.settings_store import SettingsStore
from tests.test_settings import make_cfg

CFG = make_cfg()
URL = "https://example.test/points/41,-122.4"


class Script:
    def __init__(self, reply) -> None:
        self.reply = reply  # an NwsReply, or an exception to raise
        self.calls: list[str] = []

    async def __call__(self, url: str) -> NwsReply:
        self.calls.append(url)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


class Rig:
    def __init__(self, tmp_path, reply, **changes) -> None:
        self.path = tmp_path / "settings.json"
        self.store = SettingsStore(self.path, CFG)
        if changes:
            self.store.save(self.store.version, replace(self.store.current(), **changes))
        self.fetch = Script(reply)
        self.saved = 0

    async def seed(self) -> None:
        await seed_weather_alerts(self.store, self.fetch, URL, self._saved)

    def _saved(self) -> None:
        self.saved += 1

    def reloaded(self):
        return SettingsStore(self.path, CFG).current()


def covered() -> NwsReply:
    return NwsReply(200, b"{}")


def other(id="weather-alerts", name="Mine") -> Activity:
    return Activity(id=id, name=name, enabled=True, entity="sensor.x", template={"type": "text", "title": "T"})


async def test_a_covered_point_gets_the_activity_and_the_flag_once(tmp_path):
    rig = Rig(tmp_path, covered())
    await rig.seed()
    [added] = rig.store.current().activities
    assert (added.name, added.enabled, added.entity, added.template.type) == (
        "Weather alerts", True, "nws.alerts", "alert")
    assert added.template.min_severity == "Moderate" and added.active_when is None
    assert rig.store.current().weather_alerts_seeded and rig.saved == 1
    assert rig.reloaded().activities == rig.store.current().activities and rig.fetch.calls == [URL]


async def test_a_point_outside_coverage_sets_the_flag_and_adds_nothing(tmp_path):
    rig = Rig(tmp_path, NwsReply(404, b"{}"))
    await rig.seed()
    assert rig.store.current().activities == () and rig.store.current().weather_alerts_seeded
    assert rig.reloaded().weather_alerts_seeded and rig.saved == 1


async def test_a_failure_changes_nothing_so_the_next_start_retries(tmp_path):
    for reply in (NwsReply(500, b""), NwsReply(301, b""), NwsFetchFailed("timeout")):
        rig = Rig(tmp_path, reply)
        await rig.seed()
        assert not rig.store.current().weather_alerts_seeded and rig.store.current().activities == ()
        assert rig.saved == 0 and not rig.path.exists()


async def test_a_set_flag_means_no_fetch_and_a_deleted_activity_stays_deleted(tmp_path):
    rig = Rig(tmp_path, covered(), weather_alerts_seeded=True)
    await rig.seed()
    assert rig.fetch.calls == [] and rig.store.current().activities == () and rig.saved == 0


async def test_a_full_activities_list_gets_the_flag_and_a_warning_but_no_activity(tmp_path, caplog):
    caplog.set_level(logging.WARNING, logger="director.nws.seed")
    full = tuple(other(f"a{i}", f"A{i}") for i in range(MAX_ACTIVITIES))
    rig = Rig(tmp_path, covered(), activities=full)
    await rig.seed()
    assert rig.store.current().activities == full and rig.store.current().weather_alerts_seeded
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


async def test_the_seeded_activity_goes_first_so_selection_shows_it_ahead_of_existing_ones(tmp_path):
    mine = other("rain", "Rain")
    rig = Rig(tmp_path, covered(), activities=(mine,))
    await rig.seed()
    added, existing = rig.store.current().activities
    assert added.name == "Weather alerts" and existing == mine


async def test_an_id_clash_gets_a_unique_slug_and_the_existing_activities_follow_unchanged(tmp_path):
    mine = other("weather-alerts")
    rig = Rig(tmp_path, covered(), activities=(mine,))
    await rig.seed()
    added, first = rig.store.current().activities
    assert first == mine and added.id == "weather-alerts-2"


async def test_a_save_that_lands_during_the_fetch_is_not_overwritten(tmp_path):
    rig = Rig(tmp_path, covered())
    mine = other("note", "Note")

    async def fetch(url: str) -> NwsReply:  # an API save arrives while the request is in flight
        rig.store.save(rig.store.version, replace(rig.store.current(), activities=(mine,)))
        return covered()

    await seed_weather_alerts(rig.store, fetch, URL, rig._saved)
    assert [a.id for a in rig.store.current().activities] == ["weather-alerts", "note"]


async def test_a_read_only_store_is_never_written_and_the_seed_skips_with_one_info_line(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="director.nws.seed")
    content = "{not json"
    (tmp_path / "settings.json").write_text(content)
    rig = Rig(tmp_path, covered())
    await rig.seed()
    assert (tmp_path / "settings.json").read_text() == content and rig.saved == 0 and rig.fetch.calls == []
    assert len([r for r in caplog.records if r.name == "director.nws.seed"]) == 1


def test_only_200_and_404_answer_whether_the_nws_covers_a_point():
    assert (coverage(200), coverage(404)) == (True, False)
    assert [coverage(status) for status in (301, 429, 500, 503)] == [None] * 4
