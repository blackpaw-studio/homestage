"""The Apple TV library: `<data>/apple_tvs.json` plus one 0600 credentials file per device."""

from __future__ import annotations

import json
import logging
import os
import stat

import pytest

from director.apple_tv_store import (
    CREDS_DIR,
    LIBRARY_FILE,
    MAX_DEVICES,
    MAX_RECENT_APPS,
    AppleTv,
    AppleTvCreds,
    AppleTvStore,
    TooMany,
)
from director.config import Credentials

SENTINEL_AIR = "SENTINEL-AIRPLAY-5e1c"
SENTINEL_COMP = "SENTINEL-COMPANION-77ab"


def device(id="living-room", name="Living Room", companion=True, **extra) -> AppleTv:
    return AppleTv.model_validate({
        "id": id, "name": name, "model": "Apple TV 4K", "identifiers": ["AA:BB:CC:00:00:01", f"uuid-{id}"],
        "address": "192.0.2.40", "paired": {"airplay": True, "companion": companion}, **extra})


def creds(companion=True) -> AppleTvCreds:
    return AppleTvCreds(Credentials(SENTINEL_AIR), Credentials(SENTINEL_COMP) if companion else None)


def test_a_saved_device_and_its_credentials_round_trip(tmp_path):
    store = AppleTvStore(tmp_path)
    store.save_device(device(), creds())
    reloaded = AppleTvStore(tmp_path)
    assert reloaded.library.devices == (device(),)
    loaded = reloaded.creds("living-room")
    assert (loaded.airplay.reveal(), loaded.companion.reveal()) == (SENTINEL_AIR, SENTINEL_COMP)


def test_airplay_only_credentials_round_trip_without_companion(tmp_path):
    store = AppleTvStore(tmp_path)
    store.save_device(device(companion=False), creds(companion=False))
    assert AppleTvStore(tmp_path).creds("living-room").companion is None


def test_saving_an_existing_id_replaces_it_in_place(tmp_path):
    store = AppleTvStore(tmp_path)
    store.save_device(device(), creds())
    store.save_device(device("bedroom", "Bedroom"), creds())
    store.save_device(device(name="Living Room 2"), creds(companion=False))
    assert [d.name for d in AppleTvStore(tmp_path).library.devices] == ["Living Room 2", "Bedroom"]
    assert store.creds("living-room").companion is None


def test_credentials_are_owner_only_even_under_umask_000(tmp_path):
    old = os.umask(0)
    try:
        AppleTvStore(tmp_path / "data").save_device(device(), creds())
    finally:
        os.umask(old)
    creds_dir = tmp_path / "data" / CREDS_DIR
    assert stat.S_IMODE(creds_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE((creds_dir / "living-room.json").stat().st_mode) == 0o600


def test_the_library_file_never_holds_credentials(tmp_path):
    AppleTvStore(tmp_path).save_device(device(), creds())
    text = (tmp_path / LIBRARY_FILE).read_text()
    assert SENTINEL_AIR not in text and SENTINEL_COMP not in text
    assert SENTINEL_AIR not in repr(creds()) + repr(AppleTvStore(tmp_path).library)


def test_a_failed_library_write_leaves_the_old_files(tmp_path):
    store = AppleTvStore(tmp_path)
    store.save_device(device(), creds(companion=False))
    before = {p.name: p.read_bytes() for p in (tmp_path / LIBRARY_FILE, tmp_path / CREDS_DIR / "living-room.json")}

    def failing(fh, text):
        if '"devices"' in text:
            raise OSError(28, "No space left on device")
        fh.write(text)

    with pytest.raises(OSError):
        AppleTvStore(tmp_path, writer=failing).save_device(device(name="Renamed"), creds())
    after = {p.name: p.read_bytes() for p in (tmp_path / LIBRARY_FILE, tmp_path / CREDS_DIR / "living-room.json")}
    assert after == before
    assert stat.S_IMODE((tmp_path / CREDS_DIR / "living-room.json").stat().st_mode) == 0o600


def test_a_failed_first_save_leaves_no_credentials_behind(tmp_path):
    def failing(fh, text):
        if '"devices"' in text:
            raise OSError(28, "No space left on device")
        fh.write(text)

    with pytest.raises(OSError):
        AppleTvStore(tmp_path, writer=failing).save_device(device(), creds())
    assert not (tmp_path / CREDS_DIR / "living-room.json").exists()
    assert AppleTvStore(tmp_path).library.devices == ()


def test_a_sixth_device_is_too_many(tmp_path):
    store = AppleTvStore(tmp_path)
    for i in range(MAX_DEVICES):
        store.save_device(device(f"tv-{i}", f"TV {i}"), creds())
    with pytest.raises(TooMany):
        store.save_device(device("tv-5", "TV 5"), creds())
    assert not (tmp_path / CREDS_DIR / "tv-5.json").exists()
    store.save_device(device("tv-0", "TV zero"), creds())  # replacing one is fine at the limit


def test_remove_drops_the_record_then_the_credentials(tmp_path):
    store = AppleTvStore(tmp_path)
    store.save_device(device(), creds())
    store.save_device(device("bedroom", "Bedroom"), creds())
    store.remove("living-room")
    assert [d.id for d in AppleTvStore(tmp_path).library.devices] == ["bedroom"]
    assert not (tmp_path / CREDS_DIR / "living-room.json").exists()
    assert store.creds("living-room") is None
    store.remove("living-room")  # idempotent


def test_a_corrupt_library_loads_empty_with_a_reason_and_no_secrets(tmp_path, caplog):
    AppleTvStore(tmp_path).save_device(device(), creds())
    (tmp_path / LIBRARY_FILE).write_text('{"devices": [{"id": "Bad Id"}]}')
    with caplog.at_level(logging.DEBUG):
        assert AppleTvStore(tmp_path).library.devices == ()
    assert "apple_tvs.json" in caplog.text and SENTINEL_AIR not in caplog.text


def test_unreadable_credentials_read_as_none(tmp_path, caplog):
    store = AppleTvStore(tmp_path)
    store.save_device(device(), creds())
    (tmp_path / CREDS_DIR / "living-room.json").write_text("not json " + SENTINEL_AIR)
    with caplog.at_level(logging.DEBUG):
        assert store.creds("living-room") is None
    assert SENTINEL_AIR not in caplog.text


def test_recent_apps_keep_twenty_most_recent_first_without_repeats(tmp_path):
    store = AppleTvStore(tmp_path)
    store.save_device(device(), creds())
    for i in range(MAX_RECENT_APPS + 3):
        store.note_app("living-room", f"com.example.app{i}", f"App {i}")
    store.note_app("living-room", "com.example.app5", "App five")
    recent = AppleTvStore(tmp_path).library.get("living-room").recent_apps
    assert len(recent) == MAX_RECENT_APPS
    assert (recent[0].bundle_id, recent[0].name) == ("com.example.app5", "App five")
    assert recent[1].bundle_id == "com.example.app22"
    assert len({a.bundle_id for a in recent}) == MAX_RECENT_APPS


def test_noting_the_app_already_first_writes_nothing(tmp_path):
    writes = []

    def counting(fh, text):
        writes.append(text)
        fh.write(text)

    store = AppleTvStore(tmp_path, writer=counting)
    store.save_device(device(), creds())
    store.note_app("living-room", "com.netflix.Netflix", "Netflix")
    count = len(writes)
    store.note_app("living-room", "com.netflix.Netflix", "Netflix")
    store.note_app("unknown", "com.netflix.Netflix", "Netflix")
    store.note_app("living-room", "not a bundle id", None)
    assert len(writes) == count


def test_the_library_json_is_the_documented_shape(tmp_path):
    AppleTvStore(tmp_path).save_device(device(), creds())
    data = json.loads((tmp_path / LIBRARY_FILE).read_text())
    assert set(data["devices"][0]) == {"id", "name", "model", "identifiers", "address", "paired", "recent_apps"}


@pytest.mark.parametrize("bad", ["../receiver", "a/b", "", "Living"])
def test_a_creds_path_never_leaves_the_creds_directory(tmp_path, bad):
    with pytest.raises(ValueError):
        AppleTvStore(tmp_path).creds(bad)
