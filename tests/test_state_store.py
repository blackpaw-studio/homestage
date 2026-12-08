"""Persisted runner state: suppressions, skip-until-midnight and the last show."""

import json
import logging
from datetime import datetime, timezone

import pytest

from director.evaluator import Suppression
from director.state_store import LastShow, Persisted, StateStore

SKIP = datetime(2026, 12, 6, 5, 0, tzinfo=timezone.utc)
ENDED = datetime(2026, 12, 5, 23, 43, tzinfo=timezone.utc)
SUP = Suppression("golden", datetime(2026, 12, 5, 21, 15, tzinfo=timezone.utc),
                  datetime(2026, 12, 5, 22, 15, tzinfo=timezone.utc))
SUP2 = Suppression("noise", datetime(2026, 12, 5, 23, 0, tzinfo=timezone.utc), SKIP)
FULL = Persisted(suppressions=(SUP, SUP2), skip_until=SKIP,
                 last_show=LastShow(ENDED, "stopped", rule_id="golden", source_id="camera"))


def store_at(tmp_path, **kw) -> StateStore:
    return StateStore(tmp_path / "state.json", **kw)


def write(tmp_path, data) -> None:
    (tmp_path / "state.json").write_text(data if isinstance(data, str) else json.dumps(data))


def test_round_trip(tmp_path):
    store_at(tmp_path).save(FULL)
    assert store_at(tmp_path).load() == FULL


def test_round_trip_empty(tmp_path):
    store_at(tmp_path).save(FULL)
    store_at(tmp_path).save(Persisted())
    assert store_at(tmp_path).load() == Persisted()


def test_missing_file_is_empty_state(tmp_path):
    assert store_at(tmp_path).load() == Persisted()


def test_a_v2_backoff_until_becomes_skip_until(tmp_path):
    write(tmp_path, {"backoff_until": SKIP.isoformat(), "backoff_cause": "stopped",
                     "last_show": {"ended_at": ENDED.isoformat(), "reason": "stopped"}})
    assert store_at(tmp_path).load() == Persisted(skip_until=SKIP, last_show=LastShow(ENDED, "stopped"))


def test_skip_until_wins_over_a_stale_backoff_until(tmp_path):
    write(tmp_path, {"skip_until": None, "backoff_until": SKIP.isoformat()})
    assert store_at(tmp_path).load() == Persisted()


def test_a_saved_file_has_no_legacy_fields(tmp_path):
    store_at(tmp_path).save(FULL)
    data = json.loads((tmp_path / "state.json").read_text())
    assert set(data) == {"suppressions", "skip_until", "last_show"}
    assert data["suppressions"][0] == {"rule_id": "golden", "activation_start": SUP.activation_start.isoformat(),
                                       "expires_at": SUP.expires_at.isoformat()}


@pytest.mark.parametrize(
    "bad",
    [
        {"rule_id": "x", "activation_start": "yesterday", "expires_at": SKIP.isoformat()},
        {"rule_id": "x", "activation_start": "2026-12-05T21:15:00", "expires_at": SKIP.isoformat()},
        {"rule_id": 5, "activation_start": SKIP.isoformat(), "expires_at": SKIP.isoformat()},
        {"activation_start": SKIP.isoformat(), "expires_at": SKIP.isoformat()},
        "golden",
    ],
)
def test_a_bad_suppression_is_dropped_and_the_others_are_kept(tmp_path, caplog, bad):
    good = json.loads(json.dumps({"rule_id": SUP.rule_id, "activation_start": SUP.activation_start.isoformat(),
                                  "expires_at": SUP.expires_at.isoformat()}))
    write(tmp_path, {"suppressions": [bad, good], "skip_until": SKIP.isoformat(), "last_show": None})
    with caplog.at_level(logging.WARNING):
        assert store_at(tmp_path).load() == Persisted(suppressions=(SUP,), skip_until=SKIP)
    assert "suppression" in caplog.text


@pytest.mark.parametrize(
    "extra",
    [
        {"last_show": {"ended_at": "yesterday", "reason": "stopped"}},
        {"last_show": {"ended_at": "2026-06-21T23:43:00", "reason": "stopped"}},
        {"last_show": {"ended_at": ENDED.isoformat(), "reason": 5}},
        {"last_show": {"ended_at": ENDED.isoformat(), "reason": "stopped", "rule_id": 5}},
        {"last_show": "stopped"},
        {"skip_until": "tomorrow"},
        {"suppressions": "nope"},
    ],
)
def test_one_bad_field_costs_only_that_field(tmp_path, extra):
    base = {"suppressions": [], "skip_until": SKIP.isoformat(),
            "last_show": {"ended_at": ENDED.isoformat(), "reason": "stopped"}}
    write(tmp_path, {**base, **extra})
    loaded = store_at(tmp_path).load()
    expected = Persisted(skip_until=None if "skip_until" in extra else SKIP,
                         last_show=None if "last_show" in extra else LastShow(ENDED, "stopped"))
    assert loaded == expected


@pytest.mark.parametrize("content", ["{not json", "[]"])
def test_corrupt_file_is_empty_state_with_warning(tmp_path, caplog, content):
    write(tmp_path, content)
    with caplog.at_level(logging.WARNING):
        assert store_at(tmp_path).load() == Persisted()
    assert any("state" in r.message.lower() for r in caplog.records)


def test_failed_write_leaves_old_file_intact(tmp_path):
    path = tmp_path / "state.json"
    StateStore(path).save(FULL)
    before = path.read_text()

    def failing_writer(fh, text):
        fh.write(text[:5])
        raise OSError("disk full")

    with pytest.raises(OSError):
        StateStore(path, writer=failing_writer).save(Persisted())
    assert path.read_text() == before
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]
