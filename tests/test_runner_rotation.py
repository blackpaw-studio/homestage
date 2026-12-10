"""Rule rotation through the runner: one AirPlay session throughout; a source change is a cut, the same source only relabels."""

from datetime import timedelta

from director.end_reason import EndReason
from director.evaluator import Suppression
from director.settings import EffectiveSettings
from director.state_store import StateStore
from tests.fakes import FakeSender
from tests.test_runner import FRI, HARBOR, RETRY, SKY, Harness, at, rule

DAY = {"type": "schedule", "days": ["fri"], "start": "10:00", "end": "23:00"}
START = at(FRI, 12)
SLOT = 5 * 60


def rot(id, source_id="camera", **kw):
    return rule(id, DAY, source_id=source_id, mode="rotate", **kw)


def rsettings(*rules, interval=5, interval_s=None) -> EffectiveSettings:
    return EffectiveSettings(enabled=True, retry=RETRY, sources=(HARBOR, SKY), rules=rules,
                             rotate_interval_s=interval * 60 if interval_s is None else interval_s)


def harness(tmp_path, *rules, **kw) -> Harness:
    return Harness(tmp_path, value=rsettings(*rules, **kw), start=START)


async def test_a_switch_to_another_source_is_one_cut_in_the_same_session_at_the_slot_end(tmp_path):
    async with harness(tmp_path, rot("a", "camera"), rot("b", "sky")) as h:
        assert h.playing == ("a", "camera")
        await h.clock.advance(SLOT - 1)
        assert h.playing == ("a", "camera") and h.sender.calls == 1  # no 60 s poll: only next_wake fires
        await h.clock.advance(1)
        assert h.playing == ("b", "sky")
        assert h.urls() == [HARBOR.url, SKY.url]
        assert h.sender.calls == 1 and h.sender.sessions[0].stops == 0
        assert h.splicer.cuts == [0, 1]


async def test_consecutive_slots_on_the_same_source_never_restart_the_source(tmp_path):
    async with harness(tmp_path, rot("a", "camera"), rot("b", "camera")) as h:
        seen = [h.status()["current"]["rule_id"]]
        for _ in range(3):
            await h.clock.advance(SLOT)
            seen.append(h.status()["current"]["rule_id"])
        assert seen == ["a", "b", "a", "b"]
        assert h.sender.calls == 1 and len(h.factory.instances) == 1 and h.sender.sessions[0].stops == 0
        assert h.state == "playing"
        assert h.status()["last_show"] is None


async def test_status_while_rotating_names_the_position_and_the_slot_end(tmp_path):
    async with harness(tmp_path, rot("a", "camera"), rot("b", "sky"), rot("c", "camera")) as h:
        await h.clock.advance(SLOT)
        cur = h.status()["current"]
        assert cur["rule_id"] == "b" and cur["until_kind"] == "rotation"
        assert cur["rotation"] == {"index": 2, "count": 3, "next_rule_id": "c",
                                   "slot_ends_at": START + timedelta(seconds=2 * SLOT)}
        assert cur["until"] == START + timedelta(seconds=2 * SLOT)


async def test_a_plain_show_reports_no_rotation(tmp_path):
    async with harness(tmp_path, rot("a")) as h:
        cur = h.status()["current"]
        assert cur["rotation"] is None and cur["until_kind"] == "window"


async def test_the_interval_setting_sets_the_slot_length(tmp_path):
    async with harness(tmp_path, rot("a", "camera"), rot("b", "sky"), interval=2) as h:
        await h.clock.advance(119)
        assert h.playing == ("a", "camera")
        await h.clock.advance(1)
        assert h.playing == ("b", "sky")


async def test_a_15_second_interval_rotates_every_15_seconds(tmp_path):
    async with harness(tmp_path, rot("a", "camera"), rot("b", "sky"), interval_s=15) as h:
        await h.clock.advance(14)
        assert h.playing == ("a", "camera")
        await h.clock.advance(1)
        assert h.playing == ("b", "sky")


async def test_stopping_a_rotated_show_dismisses_the_whole_rotation(tmp_path):
    async with harness(tmp_path, rot("a", "camera"), rot("b", "sky"), rot("c", "camera")) as h:
        await h.stop()
        await h.clock.advance(1)
        assert h.state == "idle" and h.sender.calls == 1
        saved = StateStore(tmp_path / "state.json").load()
        assert {s.rule_id for s in saved.suppressions} == {"a", "b", "c"}
        h.assert_no_resources()
        await h.clock.advance(SLOT)
        assert h.state == "idle"


async def test_exhausted_retries_dismiss_only_the_failing_rotation_slot(tmp_path):
    from director.sender import DeviceUnreachable

    sender = FakeSender([DeviceUnreachable("no route")] * 4)
    async with Harness(tmp_path, sender=sender, value=rsettings(rot("a", "camera"), rot("b", "sky"), rot("c", "camera")),
                       start=START) as h:
        await h.clock.advance(15 + 60 + 180 + 1)
        saved = StateStore(tmp_path / "state.json").load()
        assert {s.rule_id for s in saved.suppressions} == {"a"}


async def test_a_rule_joining_mid_slot_waits_and_a_same_source_join_does_not_restart(tmp_path):
    async with harness(tmp_path, rot("a", "camera")) as h:
        h.settings.value = rsettings(rot("a", "camera"), rot("b", "camera"))
        h.runner.settings_changed()
        await h.clock.advance(1)
        assert h.status()["current"]["rotation"]["count"] == 2
        assert h.sender.calls == 1 and h.status()["current"]["rule_id"] == "a"
        await h.clock.advance(SLOT)
        assert h.status()["current"]["rule_id"] == "b" and h.sender.calls == 1


async def test_a_cast_over_dismisses_every_rotate_rule_so_the_receiver_is_left_alone(tmp_path):
    async with harness(tmp_path, rot("a", "camera"), rot("b", "sky"), rot("c", "camera")) as h:
        h.sender.sessions[-1].end(EndReason.TAKEN_OVER)
        await h.clock.advance(1)
        assert h.state == "idle" and h.sender.calls == 1
        saved = StateStore(tmp_path / "state.json").load()
        assert {s.rule_id for s in saved.suppressions} == {"a", "b", "c"}
        assert all(s.expires_at == at(FRI, 23) for s in saved.suppressions)
        h.assert_no_resources()
        await h.clock.advance(SLOT)
        assert h.state == "idle"


async def test_a_receiver_stop_dismisses_the_whole_rotation_too(tmp_path):
    async with harness(tmp_path, rot("a", "camera"), rot("b", "sky")) as h:
        h.sender.sessions[-1].end(EndReason.RECEIVER_STOPPED)
        await h.clock.advance(1)
        assert h.state == "idle"
        saved = StateStore(tmp_path / "state.json").load()
        assert {s.rule_id for s in saved.suppressions} == {"a", "b"}


async def test_a_rotation_dismissed_by_a_cast_over_plays_again_after_resume(tmp_path):
    async with harness(tmp_path, rot("a", "camera"), rot("b", "sky")) as h:
        h.sender.sessions[-1].end(EndReason.TAKEN_OVER)
        await h.clock.advance(1)
        await h.runner.resume()
        await h.clock.advance(1)
        assert h.state == "playing"
