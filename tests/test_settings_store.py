"""SettingsStore: schema-2 settings.json overlaid on the YAML, v1 migration, versioned atomic saves."""

import json
import logging
from dataclasses import replace
from datetime import date, timedelta

import pytest

from director.config import Config
from director.rules import SunTrigger
from director.scheduler import Scheduler
from director.settings import from_config, parse_patch, to_dict, to_file_dict, validate
from director.settings_store import SettingsReadOnly, SettingsStore, StaleVersion
from tests.test_config import VALID
from tests.test_settings import CROP, CAM_URL, make_cfg, raw, rule, source

CFG = make_cfg()
DEFAULTS = from_config(CFG)


def edited(**changes):
    return replace(DEFAULTS, **changes)


def store_at(tmp_path, **kw) -> SettingsStore:
    return SettingsStore(tmp_path / "settings.json", CFG, **kw)


def v1_file(tmp_path, version=4, **settings) -> str:
    body = {"enabled": True, "source_url": "http://x/y.m3u8", "crop": {"x": 2, "y": 4, "size": 6},
            "window": {"before_min": -5, "after_min": 20}, "retry_count": 7, **settings}
    text = json.dumps({"version": version, "settings": body})
    (tmp_path / "settings.json").write_text(text)
    return text


def test_missing_file_gives_the_migrated_yaml_at_version_zero(tmp_path):
    store = store_at(tmp_path)
    assert store.current() == DEFAULTS
    assert store.version == 0
    assert [s.id for s in store.current().sources] == ["camera"]


def test_missing_file_without_a_camera_is_empty_and_quiet(tmp_path, caplog):
    cfg = Config.model_validate({k: v for k, v in VALID.items() if k != "source_url"})
    with caplog.at_level(logging.WARNING):
        store = SettingsStore(tmp_path / "settings.json", cfg)
    assert store.current().sources == () and store.current().rules == ()
    assert caplog.text == ""


def test_v1_file_loads_as_v2_and_the_file_is_untouched(tmp_path):
    before = v1_file(tmp_path)
    store = store_at(tmp_path)
    s = store.current()
    assert store.version == 4
    (src,) = s.sources
    assert (src.id, src.name, src.url, src.crop.x, src.crop.w) == ("camera", "Camera", "http://x/y.m3u8", 2, 6)
    (r,) = s.rules
    assert (r.id, r.name, r.source_id) == ("golden-hour", "Golden hour", "camera")
    assert r.trigger == SunTrigger(type="sun", event="sunset", start_offset_min=5, end_offset_min=20)
    assert s.retry.count == 7 and s.retry.delays_s == CFG.retry.delays_s
    assert (tmp_path / "settings.json").read_text() == before


def test_v1_disabled_flag_survives_migration(tmp_path):
    v1_file(tmp_path, enabled=False)
    assert store_at(tmp_path).current().enabled is False


@pytest.mark.parametrize("day", [date(2026, 3, 8), date(2026, 6, 21), date(2026, 12, 21)])
def test_migrated_v1_rule_reproduces_the_v1_window_exactly(tmp_path, day):
    from director.config import WindowConfig

    v1_file(tmp_path, window={"before_min": 180, "after_min": 180})
    trigger = store_at(tmp_path).current().rules[0].trigger
    scheduler = Scheduler(CFG.location, WindowConfig(before_min=180, after_min=180))
    sunset, v1 = scheduler.sunset_for(day), scheduler.window_for(day)
    assert trigger.event == "sunset"
    assert sunset + timedelta(minutes=trigger.start_offset_min) == v1.start
    assert sunset + timedelta(minutes=trigger.end_offset_min) == v1.end


def test_first_save_writes_schema_2_and_a_reload_round_trips(tmp_path):
    v1_file(tmp_path)
    store = store_at(tmp_path)
    migrated = store.current()
    assert store.save(4, edited(enabled=False, sources=migrated.sources, rules=migrated.rules)) == 5
    data = json.loads((tmp_path / "settings.json").read_text())
    assert data["version"] == 5 and data["schema"] == 2
    assert data["settings"]["rules"][0]["trigger"] == {
        "type": "sun", "event": "sunset", "start_offset_min": 5, "end_offset_min": 20}
    reloaded = store_at(tmp_path)
    assert reloaded.version == 5 and reloaded.current() == store.current()


def test_saved_file_has_the_documented_shape(tmp_path):
    store_at(tmp_path).save(0, edited(enabled=False))
    data = json.loads((tmp_path / "settings.json").read_text())
    assert data == {"version": 1, "schema": 2, "settings": to_file_dict(edited(enabled=False))}
    assert data["settings"]["sources"][0] == {
        "id": "camera", "name": "Camera", "kind": "stream", "url": CAM_URL,
        "crop": {"x": 200, "y": 0, "size": 1440}}


def test_v2_file_with_unknown_ids_loads_as_saved(tmp_path):
    body = raw(sources=[source("my-cam", crop=dict(CROP))], rules=[rule("r1", source_id="my-cam")])
    (tmp_path / "settings.json").write_text(json.dumps({"version": 9, "schema": 2, "settings": body}))
    store = store_at(tmp_path)
    assert store.version == 9
    assert store.current().rules[0].id == "r1" and store.current().sources[0].id == "my-cam"


def test_stale_save_is_rejected_and_changes_nothing(tmp_path):
    store = store_at(tmp_path)
    store.save(0, edited(enabled=False))
    with pytest.raises(StaleVersion) as exc:
        store.save(0, edited(enabled=True))
    assert exc.value.current_version == 1
    assert store.current().enabled is False
    assert store_at(tmp_path).current().enabled is False


def test_failing_writer_leaves_the_old_file_and_state_intact(tmp_path):
    ok = store_at(tmp_path)
    ok.save(0, edited(enabled=False))
    before = (tmp_path / "settings.json").read_text()

    def failing_writer(fh, text):
        fh.write(text[:5])
        raise OSError("disk full")

    broken = store_at(tmp_path, writer=failing_writer)
    with pytest.raises(OSError):
        broken.save(1, edited(enabled=True))
    assert (tmp_path / "settings.json").read_text() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["settings.json"]
    assert broken.current().enabled is False and broken.version == 1


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        "[]",
        json.dumps({"version": 2}),
        json.dumps({"version": "2", "settings": {}}),
        json.dumps({"version": 2, "settings": {"enabled": True}}),
        json.dumps({"version": 2, "schema": 3, "settings": raw()}),
        json.dumps({"version": 2, "settings": {  # v1 with an ftp url
            "enabled": True, "source_url": "ftp://x/y", "crop": {"x": 0, "y": 0, "size": 100},
            "window": {"before_min": 45, "after_min": 15}, "retry_count": 3}}),
        json.dumps({"version": 2, "settings": {  # v1 with an odd crop
            "enabled": True, "source_url": "http://x/y", "crop": {"x": 1, "y": 0, "size": 100},
            "window": {"before_min": 45, "after_min": 15}, "retry_count": 3}}),
        json.dumps({"version": 2, "schema": 2, "settings": raw(rules=[rule("r", source_id="gone")])}),
        json.dumps({"version": 2, "schema": 2, "settings": raw(sources=[source("camera", url="ftp://x")])}),
    ],
)
def test_unusable_file_falls_back_to_the_migrated_yaml_with_a_warning(tmp_path, caplog, content):
    (tmp_path / "settings.json").write_text(content)
    with caplog.at_level(logging.WARNING):
        store = store_at(tmp_path)
    assert store.current() == DEFAULTS and store.version == 0
    assert "settings" in caplog.text


def test_unreadable_file_falls_back(tmp_path):
    (tmp_path / "settings.json").mkdir()  # reading a directory raises OSError
    assert store_at(tmp_path).current() == DEFAULTS


def test_an_unusable_file_is_read_only_and_a_save_is_refused_without_touching_it(tmp_path, caplog):
    unknown_field = json.dumps({"version": 3, "schema": 2, "settings": {**raw(), "from_a_newer_build": 1}})
    for content in (unknown_field, "{not json"):
        path = tmp_path / "settings.json"
        path.write_text(content)
        store = store_at(tmp_path)
        assert store.read_only and store.current() == DEFAULTS and store.version == 0
        with caplog.at_level(logging.ERROR, logger="director.settings_store"):
            caplog.clear()
            for _ in range(3):
                with pytest.raises(SettingsReadOnly) as err:
                    store.save(0, edited(enabled=False))
            assert str(path) in str(err.value) and "blocked" in str(err.value)
            assert len([r for r in caplog.records if r.levelno == logging.ERROR]) == 1  # once, not per save
        assert path.read_text() == content
        assert sorted(p.name for p in tmp_path.iterdir()) == ["settings.json"]


def test_a_file_that_cannot_be_read_is_read_only_too(tmp_path):
    (tmp_path / "settings.json").mkdir()  # reading a directory raises OSError
    store = store_at(tmp_path)
    with pytest.raises(SettingsReadOnly):
        store.save(0, edited(enabled=False))


def test_a_missing_file_is_not_read_only_and_the_first_save_creates_it(tmp_path):
    store = store_at(tmp_path)
    assert not store.read_only
    assert store.save(0, edited(enabled=False)) == 1
    assert store_at(tmp_path).current().enabled is False


def test_a_save_of_another_section_keeps_the_location_override(tmp_path):
    from director.config import LocationConfig

    loc = LocationConfig(lat=41.2, lon=-122.6, tz="America/Denver")
    store = store_at(tmp_path)
    store.save(0, edited(location=loc))
    assert store_at(tmp_path).current().location == loc
    assert "location" in json.loads((tmp_path / "settings.json").read_text())["settings"]


def test_the_read_only_store_refuses_a_location_save(tmp_path):
    from director.config import LocationConfig

    (tmp_path / "settings.json").write_text("not json")
    store = store_at(tmp_path)
    with pytest.raises(SettingsReadOnly):
        store.save(0, edited(location=LocationConfig(lat=41.2, lon=-122.6, tz="America/Denver")))


def test_calendar_secrets_are_stored_in_the_file_and_reload(tmp_path, caplog):
    body = raw(calendar_sources=[
        {"id": None, "kind": "ics", "name": "Family", "url": "https://example.com/private-SECRET.ics"},
        {"id": None, "kind": "caldav", "name": "Cloud", "server": "https://cloud.example.com", "username": "me",
         "password": "SECRET-pw", "calendars": [{"url": "https://cloud.example.com/c/", "name": "C"}]}])
    saved = validate(parse_patch(body), CFG, {CAM_URL: (2560, 1440)}, DEFAULTS)
    with caplog.at_level(logging.DEBUG):
        store_at(tmp_path).save(0, saved)
        reloaded = store_at(tmp_path)
    assert not reloaded.read_only and reloaded.current() == saved
    link, cloud = reloaded.current().calendar_sources
    assert (link.url, cloud.password) == ("https://example.com/private-SECRET.ics", "SECRET-pw")
    assert "SECRET" not in caplog.text


def test_a_file_with_an_unusable_calendar_source_logs_no_secret(tmp_path, caplog):
    body = raw(calendar_sources=[
        {"id": "a", "kind": "ics", "name": "A", "url": "ftp://x/private-SECRET.ics"},
        {"id": "b", "kind": "caldav", "name": "B", "server": "http://x", "username": "me", "password": ["SECRET-pw"],
         "calendars": []}])
    (tmp_path / "settings.json").write_text(json.dumps({"version": 1, "schema": 2, "settings": body}))
    with caplog.at_level(logging.DEBUG):
        assert store_at(tmp_path).read_only
    assert "SECRET" not in caplog.text


def test_settings_without_native_calendars_keep_the_older_file_shape(tmp_path):
    store_at(tmp_path).save(0, edited(enabled=False))
    assert "calendar_sources" not in json.loads((tmp_path / "settings.json").read_text())["settings"]
