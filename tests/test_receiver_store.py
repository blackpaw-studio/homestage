"""The wizard's receiver record and credentials at rest."""

import json
import logging
import os
import stat

import pytest

from director.config import AirPlayServiceConfig, Credentials
from director.receiver_store import CREDS_FILE, CREDS_MODE, RECORD_FILE, ReceiverRecord, load, save

SENTINEL = "SENTINEL-SECRET-7f3a9c"

RECORD = ReceiverRecord(
    name="Living Room",
    ip="192.168.1.50",
    airplay_service=AirPlayServiceConfig(identifier="AA:BB:CC:DD:EE:FF", port=7000, name="Living Room",
                                         properties={"model": "HomeAccessory17,1"}),
    client_name="HomeStage",
    bind_ip="192.168.1.10",
)


def test_round_trip(tmp_path):
    save(tmp_path, RECORD, Credentials(SENTINEL))
    loaded = load(tmp_path)
    assert loaded is not None
    record, creds = loaded
    assert record == RECORD
    assert creds.reveal() == SENTINEL
    assert record.model == "HomeAccessory17,1"


def test_creds_file_is_0600_even_under_a_permissive_umask(tmp_path):
    old = os.umask(0)
    try:
        save(tmp_path, RECORD, Credentials(SENTINEL))
    finally:
        os.umask(old)
    assert stat.S_IMODE((tmp_path / CREDS_FILE).stat().st_mode) == 0o600


def test_record_file_never_contains_the_credentials(tmp_path):
    save(tmp_path, RECORD, Credentials(SENTINEL))
    text = (tmp_path / RECORD_FILE).read_text()
    assert SENTINEL not in text
    assert set(json.loads(text)) == {"name", "ip", "airplay_service", "client_name", "bind_ip"}


def test_record_has_no_credentials_field():
    with pytest.raises(ValueError):
        ReceiverRecord.model_validate({**RECORD.model_dump(), "credentials": SENTINEL})


def _failing_on(call: int):
    calls = {"n": 0}

    def writer(fh, text):
        calls["n"] += 1
        if calls["n"] == call:
            raise OSError("disk full")
        fh.write(text)
        fh.flush()

    return writer


@pytest.mark.parametrize("failing_call", [1, 2], ids=["creds write fails", "record write fails"])
def test_a_failing_write_leaves_both_old_files_intact(tmp_path, failing_call):
    save(tmp_path, RECORD, Credentials("OLD-CREDS"))
    before = {p.name: p.read_text() for p in tmp_path.iterdir()}
    newer = RECORD.model_copy(update={"name": "Bedroom"})
    with pytest.raises(OSError):
        save(tmp_path, newer, Credentials(SENTINEL), writer=_failing_on(failing_call))
    assert {p.name: p.read_text() for p in tmp_path.iterdir()} == before


def test_a_failing_first_save_leaves_nothing_configured(tmp_path):
    with pytest.raises(OSError):
        save(tmp_path, RECORD, Credentials(SENTINEL), writer=_failing_on(2))
    assert load(tmp_path) is None
    assert not (tmp_path / CREDS_FILE).exists()


def test_nothing_saved_is_unconfigured(tmp_path):
    assert load(tmp_path) is None
    assert load(tmp_path / "missing") is None


def test_only_one_of_the_two_files_is_unconfigured(tmp_path, caplog):
    save(tmp_path, RECORD, Credentials(SENTINEL))
    (tmp_path / RECORD_FILE).unlink()
    with caplog.at_level(logging.INFO):
        assert load(tmp_path) is None
    assert SENTINEL not in caplog.text


@pytest.mark.parametrize("content", ["{corrupt", json.dumps({"name": "x"}), "[]"])
def test_a_corrupt_record_is_unconfigured_with_a_logged_reason_without_creds(tmp_path, caplog, content):
    save(tmp_path, RECORD, Credentials(SENTINEL))
    (tmp_path / RECORD_FILE).write_text(content)
    with caplog.at_level(logging.WARNING):
        assert load(tmp_path) is None
    assert RECORD_FILE in caplog.text
    assert SENTINEL not in caplog.text


def test_empty_credentials_are_unconfigured(tmp_path, caplog):
    save(tmp_path, RECORD, Credentials(SENTINEL))
    (tmp_path / CREDS_FILE).write_text("  \n")
    with caplog.at_level(logging.WARNING):
        assert load(tmp_path) is None
    assert CREDS_FILE in caplog.text


@pytest.mark.parametrize("field,value", [("bind_ip", "0.0.0.0"), ("bind_ip", "8.8.8.8"), ("ip", "nope"),
                                         ("client_name", " ")])
def test_record_fields_are_validated(field, value):
    with pytest.raises(ValueError):
        ReceiverRecord.model_validate({**RECORD.model_dump(), field: value})


CORRUPT = b"\xff\xfe not utf-8 \x80"


def test_unreadable_old_credentials_do_not_block_a_new_save(tmp_path):
    """Corrupt creds are exactly what re-pairing fixes, so they must not make every save fail."""
    (tmp_path / CREDS_FILE).write_bytes(CORRUPT)
    save(tmp_path, RECORD, Credentials(SENTINEL))
    record, creds = load(tmp_path)
    assert creds.reveal() == SENTINEL and record == RECORD


def test_a_failed_save_puts_unreadable_old_credentials_back_byte_for_byte(tmp_path):
    (tmp_path / CREDS_FILE).write_bytes(CORRUPT)
    with pytest.raises(OSError):
        save(tmp_path, RECORD, Credentials(SENTINEL), writer=_failing_on(2))
    path = tmp_path / CREDS_FILE
    assert path.read_bytes() == CORRUPT
    assert path.stat().st_mode & 0o777 == CREDS_MODE
