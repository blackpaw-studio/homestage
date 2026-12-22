"""The agenda rule end to end: a plain `ha_state` rule on `agenda.today` plus active hours, on the real poller,
the virtual-entity overlay and the runner. The card plays only inside the window and while events remain."""

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from director.activities.model import AGENDA_TODAY
from director.agenda.poller import AgendaPoller
from director.agenda.view import WithVirtualStates
from director.agenda.wanted import wants_agenda
from director.ha import EntityData
from director.rules import CardSource, Card
from director.settings import EffectiveSettings
from tests.fakes import settle
from tests.test_agenda_poller import Script
from tests.test_runner import RETRY, SKY, FRI, SAT, Harness, at, rule, settings

import asyncio
import pytest

NY = ZoneInfo("America/New_York")
MON = datetime(2026, 12, 21).date()
CAL = "calendar.family"
AGENDA_RULE = rule("agenda", {"type": "ha_state", "entity_id": AGENDA_TODAY, "match": {"above": 0},
                              "hold_after_min": 0},
                   source_id="sky", active_hours={"start": "07:00", "end": "10:00"})


def row(summary: str, start: str, end: str) -> dict:
    return {"summary": summary, "start": f"2026-12-21T{start}:00-05:00", "end": f"2026-12-21T{end}:00-05:00"}


def response(*rows: dict) -> dict:
    return {CAL: {"events": list(rows)}}


class Rig:
    """The runner on fakes with a real AgendaPoller feeding `agenda.today`, wired as __main__ wires it."""

    def __init__(self, tmp_path, events, start) -> None:
        self.script = Script(response(*events))
        self.h = Harness(tmp_path, start=start, value=settings(AGENDA_RULE),
                         ha_view=lambda ha: WithVirtualStates(ha, {AGENDA_TODAY: self}))
        self.poller = AgendaPoller(self.script, self.h.clock, NY, lambda: (CAL,), lambda: True, self.h.ha.entity)
        self.h.ha.entities[CAL] = EntityData("off", {})
        self.poller.add_listener(self.h.runner.agenda_changed)
        self.task: asyncio.Task | None = None

    def errors(self):
        return self.poller.errors()

    def entity(self, entity_id: str) -> EntityData | None:  # the poller, which the harness needs before it exists
        return self.poller.entity(entity_id)

    async def __aenter__(self):
        await self.h.__aenter__()
        self.task = asyncio.create_task(self.poller.run())
        await settle()
        return self

    async def __aexit__(self, *exc):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        await self.h.__aexit__(*exc)

    async def advance_to(self, hh: int, mm: int = 0) -> None:
        await self.h.clock.advance_to(at(MON, hh, mm))


async def test_the_card_starts_at_the_window_open_and_ends_with_the_last_event(tmp_path):
    async with Rig(tmp_path, [row("Dentist", "08:00", "08:30")], at(MON, 6, 30)) as rig:
        assert rig.h.playing is None  # events ahead, but before the window
        await rig.advance_to(7, 0)
        assert rig.h.playing == ("agenda", "sky")
        await rig.advance_to(8, 29)
        assert rig.h.playing == ("agenda", "sky")
        await rig.advance_to(8, 30)  # the last event ends: the count reaches 0
        assert rig.h.playing is None


async def test_the_card_ends_at_the_window_close_while_events_remain(tmp_path):
    async with Rig(tmp_path, [row("Lunch", "11:00", "12:00")], at(MON, 6, 30)) as rig:
        await rig.advance_to(7, 0)
        assert rig.h.playing == ("agenda", "sky")
        await rig.advance_to(10, 0)
        assert rig.h.playing is None


async def test_the_card_never_starts_when_every_event_has_ended(tmp_path):
    async with Rig(tmp_path, [row("Early run", "05:00", "06:00")], at(MON, 6, 30)) as rig:
        await rig.advance_to(7, 0)
        assert rig.h.playing is None
        await rig.advance_to(9, 0)
        assert rig.h.playing is None


async def test_the_card_never_starts_on_a_day_without_events(tmp_path):
    async with Rig(tmp_path, [], at(MON, 6, 30)) as rig:
        await rig.advance_to(8, 0)
        assert rig.h.playing is None


NOISE_RULE = rule("noise", {"type": "ha_state", "entity_id": "binary_sensor.noise", "match": {"equals": "on"},
                            "hold_after_min": 0}, source_id="sky")


async def test_an_agenda_rule_matches_with_home_assistant_disconnected(tmp_path):
    async with Rig(tmp_path, [row("Dentist", "08:00", "08:30")], at(MON, 6, 30)) as rig:
        rig.h.ha.connected = False
        await rig.advance_to(7, 0)
        assert rig.h.playing == ("agenda", "sky")


async def test_an_ordinary_ha_rule_does_not_match_with_home_assistant_disconnected(tmp_path):
    async with Harness(tmp_path, value=settings(NOISE_RULE)) as h:
        h.ha.connected = False
        h.ha.set("binary_sensor.noise", "on")
        await settle()
        assert h.playing is None


# ---- wants_agenda -----------------------------------------------------------------------------


def card_source(**kw) -> CardSource:
    return CardSource(id="agenda", name="Agenda", kind="card", card=Card.model_validate({"layout": "standard", **kw}))


def with_(*rules, calendars=(CAL,), **kw) -> EffectiveSettings:
    return EffectiveSettings(enabled=True, retry=RETRY, sources=(SKY,), rules=rules, calendars=calendars, **kw)


def test_the_agenda_is_wanted_by_an_enabled_rule_reading_it_when_calendars_are_listed():
    assert wants_agenda(with_(AGENDA_RULE))
    assert not wants_agenda(with_(AGENDA_RULE, calendars=()))  # an empty list keeps both features off
    assert not wants_agenda(with_())
    off = AGENDA_RULE.model_copy(update={"enabled": False})
    assert not wants_agenda(with_(off))


def test_native_calendars_alone_are_enough_to_want_it():
    # Stands in for EffectiveSettings until it carries `calendar_sources`.
    native = SimpleNamespace(calendars=(), calendar_sources=(object(),), rules=(AGENDA_RULE,), activities=(),
                             sources=(SKY,))
    assert wants_agenda(native)
    assert not wants_agenda(SimpleNamespace(**{**vars(native), "calendar_sources": ()}))


def test_a_rule_reading_some_other_entity_does_not_want_it():
    other = rule("noise", {"type": "ha_state", "entity_id": "binary_sensor.noise", "match": {"equals": "on"},
                           "hold_after_min": 5}, source_id="sky")
    assert not wants_agenda(with_(other))


# ---- the overlay ------------------------------------------------------------------------------


def test_the_overlay_adds_virtual_states_and_leaves_the_rest_alone():
    class Ha:
        connected, status = True, "connected"

        def states(self):
            return {"light.a": "on"}

        def entity(self, entity_id):
            return EntityData("on", {}) if entity_id == "light.a" else None

    class Source:
        def entity(self, entity_id):
            return EntityData("3", {})

    view = WithVirtualStates(Ha(), {AGENDA_TODAY: Source()})
    assert view.states() == {"light.a": "on", AGENDA_TODAY: "3"}
    assert view.entity(AGENDA_TODAY).state == "3" and view.entity("light.a").state == "on"
    assert view.connected and view.status == "connected"


def test_an_unavailable_virtual_entity_is_absent_from_the_states():
    class Ha:
        connected, status = True, "connected"

        def states(self):
            return {}

        def entity(self, entity_id):
            return None

    class Source:
        def entity(self, entity_id):
            return None

    assert WithVirtualStates(Ha(), {AGENDA_TODAY: Source()}).states() == {}


async def test_status_says_which_calendar_could_not_be_loaded(tmp_path):
    async with Rig(tmp_path, [], at(MON, 6, 30)) as rig:
        assert rig.h.status()["calendar_errors"] == {}
        del rig.h.ha.entities[CAL]
        assert rig.h.status()["calendar_errors"] == {CAL: "not found"}
        rig.h.ha.connected = False  # HA being down is reported on its own
        assert rig.h.status()["calendar_errors"] == {}


def test_native_calendar_errors_still_show_while_home_assistant_is_down():
    class Ha:
        connected, status = False, "disconnected"

    class Source:
        def errors(self):
            return {CAL: "no events returned", "family": "unreachable", "icloud/ab12": "auth failed"}

    assert WithVirtualStates(Ha(), {AGENDA_TODAY: Source()}).calendar_errors() == {
        "family": "unreachable", "icloud/ab12": "auth failed"}
