"""The hold: a paused session is probed until whatever has the HomeView lets go. Fake clock; the receiver
answers as recorded during a real call: `loading`, and `paused` straight after it while it refuses."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

import pytest

from director.end_reason import EndReason
from director.pause_recovery import Probe, PauseRecovery, read_probe
from tests.fakes import FakeClock, settle

REFUSED = ("loading", "paused")
RELEASED = ("loading",)
SILENT = ()
HOUR = 3600


class Receiver:
    """Answers each probe with the next scripted states, then keeps repeating the last answer."""

    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.sent: list[float] = []
        self.held: list[bool] = []
        self.ended: list[EndReason] = []
        self.clock = FakeClock(datetime(2026, 12, 5, 21, 0, tzinfo=timezone.utc))
        self.skipped = 0.0
        self.recovery = self.recovery_with()

    def recovery_with(self, **parts) -> PauseRecovery:
        wired = {"sleep": self.clock.sleep, "monotonic": self.now, "send": self.send,
                 "on_held": self.held.append, "end": self.ended.append}
        return PauseRecovery(**{**wired, **parts})

    def now(self) -> float:
        return self.clock.monotonic() + self.skipped

    def skip(self, seconds: float) -> None:
        """Time passes without the probes that would have gone out in it."""
        self.skipped += seconds

    def next_answer(self):
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    async def send(self) -> int | None:
        self.sent.append(self.clock.monotonic())
        answer = self.next_answer()
        if isinstance(answer, Exception):
            raise answer
        if answer is None or isinstance(answer, int):
            return answer
        for state in answer:
            self.recovery.on_receiver_state(state)
        return 200

    async def pause(self, then: float = 0) -> None:
        self.recovery.on_paused()
        await self.clock.advance(then)


@pytest.fixture
async def make():
    """Makes receivers, and ends each one's session with the test."""
    made: list[Receiver] = []

    def make_one(*answers, kind=Receiver):
        made.append(kind(*answers))
        return made[-1]

    yield make_one
    for r in made:
        r.recovery.cancel()
    await settle()


@pytest.mark.parametrize(
    "answered, states, expected",
    [
        (True, ["loading", "paused"], Probe.REFUSED),
        (True, ["paused", "loading"], Probe.REFUSED),
        (False, ["loading", "paused"], Probe.REFUSED),  # the receiver spoke, whatever became of the reply
        (True, ["loading"], Probe.RELEASED),
        (True, ["loading", "loading"], Probe.RELEASED),
        (False, ["loading"], Probe.INCONCLUSIVE),
        (True, [], Probe.INCONCLUSIVE),
        (True, [None], Probe.INCONCLUSIVE),
    ],
)
def test_how_a_probe_reads(answered, states, expected):
    assert read_probe(answered, states) is expected


async def test_a_pause_is_held_after_15_s_and_probed_every_5_s(make):
    r = make(REFUSED)
    await r.pause(then=14)
    assert r.sent == [] and r.held == []
    await r.clock.advance(17)
    assert r.sent == [15, 20, 25, 30] and r.held == [True] and r.ended == []


async def test_two_released_probes_in_a_row_end_the_hold_once(make):
    r = make(REFUSED, REFUSED, RELEASED)
    await r.pause(then=31)
    assert r.ended == []  # released at 25 s and asked again at 30 s, still inside that probe's 2 s
    await r.clock.advance(1)
    assert r.ended == [EndReason.RELEASED] and r.sent == [15, 20, 25, 30]
    await r.clock.advance(HOUR)
    assert r.ended == [EndReason.RELEASED] and len(r.sent) == 4


@pytest.mark.parametrize("between", [REFUSED, SILENT, 500, None, ConnectionResetError("reset")])
async def test_anything_after_one_released_probe_starts_the_count_again(make, between):
    r = make(RELEASED, between, RELEASED, REFUSED)
    await r.pause(then=2 * 60)
    assert r.ended == []


async def test_a_refusal_that_arrives_late_in_the_window_still_counts(make):
    r = make(RELEASED)
    await r.pause(then=16.9)
    r.recovery.on_receiver_state("paused")
    await r.clock.advance(10)  # the probes at 20 and 25 s are the first two in a row
    assert r.ended == []
    await r.clock.advance(1)
    assert r.ended == [EndReason.RELEASED]


async def test_states_reported_between_probes_are_not_read_as_an_answer(make):
    r = make(SILENT)
    await r.pause(then=18)
    r.recovery.on_receiver_state("loading")
    await r.clock.advance(5)
    r.recovery.on_receiver_state("loading")
    await r.clock.advance(5)
    assert r.ended == []


async def test_playing_ends_the_hold_and_the_session_goes_on(make, caplog):
    caplog.set_level(logging.INFO)
    r = make(REFUSED)
    await r.pause(then=60)
    r.recovery.on_playing()
    assert r.held == [True, False]
    sent = list(r.sent)
    await r.clock.advance(HOUR)
    assert r.sent == sent and r.ended == []
    assert "hold over after 45 s: playing again" in caplog.text


async def test_playing_inside_the_second_released_window_keeps_the_session(make):
    r = make(RELEASED)
    await r.pause(then=21)
    r.recovery.on_playing()
    await r.clock.advance(60)
    assert r.ended == [] and r.held == [True, False]


async def test_playing_before_the_hold_reports_nothing(make):
    r = make(REFUSED)
    await r.pause(then=14)
    r.recovery.on_playing()
    await r.clock.advance(60)
    assert (r.sent, r.held, r.ended) == ([], [], [])


async def test_a_new_pause_straight_after_playing_waits_the_full_15_s(make):
    r = make(REFUSED)
    await r.pause(then=60)
    r.recovery.on_playing()
    r.recovery.on_paused()
    sent = len(r.sent)
    await r.clock.advance(14)
    assert len(r.sent) == sent
    await r.clock.advance(1)
    assert len(r.sent) == sent + 1 and r.held == [True, False, True]


# ---- giving up ------------------------------------------------------------------


@pytest.mark.parametrize("answer", [SILENT, 500, None, ConnectionResetError("reset")])
async def test_a_receiver_that_never_answers_is_given_up_40_s_after_the_pause(make, answer):
    r = make(answer)
    await r.pause(then=39)
    assert r.ended == []
    await r.clock.advance(1)
    assert r.ended == [EndReason.STUCK_PAUSED] and r.sent == [15, 20, 25, 30, 35]


async def test_a_receiver_that_goes_silent_during_a_hold_is_given_up_after_40_s_of_it(make):
    r = make(*[REFUSED] * 20, SILENT)
    await r.pause(then=15 + 19 * 5 + 39)
    assert r.ended == []
    await r.clock.advance(1)
    assert r.ended == [EndReason.STUCK_PAUSED]


async def test_a_refusal_is_given_up_after_three_hours(make, caplog):
    caplog.set_level(logging.INFO)
    r = make(REFUSED)
    await r.pause(then=16)
    r.skip(3 * HOUR - 10)
    await r.clock.advance(8)  # still refused 5 s short of three hours
    assert r.ended == []
    await r.clock.advance(1)
    assert r.ended == [EndReason.STUCK_PAUSED]
    assert "hold over after 10800 s" in caplog.text


# ---- requests: one at a time, never cancelled, none once the session is ending -----


class SlowReceiver(Receiver):
    """Replies only when told to."""

    def __init__(self) -> None:
        super().__init__(SILENT)
        self.reply = asyncio.get_running_loop().create_future()
        self.replied: list[bool] = []

    async def send(self) -> int | None:
        self.sent.append(self.clock.monotonic())
        self.replied.append(await self.reply)
        return 200


async def test_no_second_probe_is_sent_while_one_is_unanswered(make):
    r = make(kind=SlowReceiver)
    await r.pause(then=30)
    assert r.sent == [15]
    r.reply.set_result(True)
    await r.clock.advance(5)
    assert r.sent == [15, 35]


async def test_a_receiver_that_never_replies_is_still_given_up_after_40_s(make):
    r = make(kind=SlowReceiver)
    await r.pause(then=40)
    assert r.ended == [EndReason.STUCK_PAUSED]
    r.reply.set_result(True)


@pytest.mark.parametrize("finish", ["on_playing", "cancel"])
async def test_a_probe_in_flight_is_left_to_finish(make, finish):
    r = make(kind=SlowReceiver)
    await r.pause(then=16)
    getattr(r.recovery, finish)()
    await settle()
    r.reply.set_result(True)
    await r.clock.advance(60)
    assert r.replied == [True] and r.sent == [15] and r.ended == []


async def test_a_probe_cancelled_from_below_does_not_end_the_hold(make):
    """pyatv may cancel its own request as a connection goes; the hold must not die with it."""
    r = make(SILENT)

    async def cancelled() -> int | None:
        r.sent.append(r.clock.monotonic())
        raise asyncio.CancelledError

    r.recovery = r.recovery_with(send=cancelled)
    await r.pause(then=40)
    assert r.ended == [EndReason.STUCK_PAUSED]


@pytest.mark.parametrize("after", [10, 16, 18])
async def test_nothing_is_sent_or_decided_once_the_session_is_ending(make, after):
    r = make(RELEASED)
    await r.pause(then=after)
    sent, held = list(r.sent), list(r.held)
    r.recovery.cancel()
    r.recovery.on_paused()
    await r.clock.advance(HOUR)
    assert r.sent == sent and r.held == held and r.ended == []


async def test_a_session_ending_as_the_probe_falls_due_sends_nothing(make):
    gate = asyncio.Event()
    r = make(REFUSED)
    r.recovery = r.recovery_with(sleep=lambda _s: gate.wait(), on_held=lambda _held: r.recovery.cancel())
    r.recovery.on_paused()
    await settle()
    gate.set()  # the hold starts, and the session ends in the same turn
    await settle()
    assert r.sent == [] and r.ended == []


# ---- the log ----------------------------------------------------------------------


async def test_the_log_has_the_start_each_change_of_answer_and_the_end(make, caplog):
    caplog.set_level(logging.INFO, logger="director.pause_recovery")
    r = make(*[REFUSED] * 8, RELEASED)
    await r.pause(then=120)
    assert [x.getMessage() for x in caplog.records] == [
        "paused for 15 s: holding the session until the HomeView is free",
        "probe refused, 0 s into the hold",
        "probe released, 40 s into the hold",
        "hold over after 47 s: the HomeView is free",
    ]


@pytest.mark.parametrize(
    "answer, why",
    [
        (500, " (reply 500)"),
        (ConnectionResetError("reset by 192.0.2.7"), " (ConnectionResetError)"),  # its text may name the home
        (None, " (no way to send play)"),
        (SILENT, ""),
    ],
)
async def test_the_log_says_why_a_probe_was_inconclusive(make, caplog, answer, why):
    caplog.set_level(logging.INFO, logger="director.pause_recovery")
    r = make(answer)
    await r.pause(then=35)
    assert [x.getMessage() for x in caplog.records if x.getMessage().startswith("probe")] == [
        f"probe inconclusive{why}, 0 s into the hold"]


async def test_the_log_shows_a_command_that_starts_to_fail(make, caplog):
    caplog.set_level(logging.INFO, logger="director.pause_recovery")
    r = make(SILENT, SILENT, ConnectionResetError("reset"), 503)
    await r.pause(then=39)
    assert [x.getMessage() for x in caplog.records if x.getMessage().startswith("probe")] == [
        "probe inconclusive, 0 s into the hold",
        "probe inconclusive (ConnectionResetError), 10 s into the hold",
        "probe inconclusive (reply 503), 15 s into the hold",
    ]


async def test_the_log_says_when_a_probe_got_no_reply(make, caplog):
    caplog.set_level(logging.INFO, logger="director.pause_recovery")
    r = make(kind=SlowReceiver)
    await r.pause(then=30)
    r.reply.set_exception(TimeoutError("no response"))
    await r.clock.advance(9)
    assert [x.getMessage() for x in caplog.records if x.getMessage().startswith("probe")] == [
        "probe inconclusive (no reply yet), 0 s into the hold",
        "probe inconclusive (TimeoutError), 20 s into the hold",
    ]


async def test_the_log_has_the_end_of_a_hold_cut_short(make, caplog):
    caplog.set_level(logging.INFO, logger="director.pause_recovery")
    r = make(REFUSED)
    await r.pause(then=30)
    r.recovery.cancel()
    r.recovery.cancel()
    assert [x.getMessage() for x in caplog.records if "hold over" in x.getMessage()] == [
        "hold over after 15 s: the session is ending"]
