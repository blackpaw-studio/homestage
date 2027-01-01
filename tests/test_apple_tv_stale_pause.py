"""An app that leaves an old pause behind: its newer playbackRate and elapsed time say it plays.

The wiring tests feed real pyatv protobuf messages through pyatv's real PlayerStateManager,
MrpMetadata, MrpPushUpdater and metadata facade; only the socket is absent.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from pyatv.const import Protocol
from pyatv.core.facade import FacadeMetadata
from pyatv.protocols.mrp import MrpMetadata, MrpPushUpdater, messages
from pyatv.protocols.mrp import protobuf as pb
from pyatv.protocols.mrp.player_state import PlayerStateManager

from director.apple_tv_pyatv import AppleTvLink
from director.apple_tv_stale_pause import COCOA_EPOCH_S, stale_pause_position

PAUSED_AT = 1000.0  # Cocoa seconds
STARTED_AT = 2000.0
NOW = STARTED_AT + 600 + COCOA_EPOCH_S
DURATION = 6000.0


def position(**changed):
    facts = dict(paused=True, rate=1.0, elapsed=0.0, elapsed_at=STARTED_AT, state_at=PAUSED_AT,
                 duration=DURATION, now=NOW)
    return stale_pause_position(**{**facts, **changed})


@pytest.mark.parametrize(("changed", "expected"), [
    ({}, 600.0),
    ({"elapsed": 30.0, "rate": 2.0}, 1230.0),
    ({"elapsed": None}, 600.0),
    ({"duration": None}, 600.0),
    ({"duration": 600.0}, 600.0),
    ({"now": STARTED_AT - 5 + COCOA_EPOCH_S}, 0.0),  # the Apple TV's clock is ahead
])
def test_a_rate_and_time_newer_than_the_pause_mean_playing(changed, expected):
    assert position(**changed) == expected


@pytest.mark.parametrize("changed", [
    {"paused": False},
    {"rate": 0.0}, {"rate": None}, {"rate": -1.0}, {"rate": float("nan")},
    {"elapsed_at": None}, {"state_at": None},
    {"state_at": STARTED_AT}, {"state_at": STARTED_AT + 1},  # a real pause, rate left at 1.0
    {"duration": 599.0},  # ended without a state update
    {"elapsed": float("nan")},
])
def test_otherwise_the_pause_stands(changed):
    assert position(**changed) is None


class Wire:
    """A real pyatv MRP stack with the socket replaced by `feed`."""

    def __init__(self) -> None:
        handlers = {}
        protocol = SimpleNamespace(listen_to=handlers.__setitem__)
        self.handlers = handlers
        psm = PlayerStateManager(protocol)
        metadata = MrpMetadata(protocol, psm, "ATV", None)
        facade = FacadeMetadata()
        facade.register(metadata, Protocol.MRP)
        dispatcher = SimpleNamespace(dispatch=lambda *_: None)
        updater = MrpPushUpdater(metadata, psm, dispatcher)
        self.atv = SimpleNamespace(metadata=facade, push_updater=updater, close=lambda: None)
        self.link = AppleTvLink(self.atv, now=lambda: NOW)

    async def feed(self, kind, fill) -> None:
        message = messages.create(kind)
        fill(pb.extract_inner(message))
        await self.handlers[kind](message)
        await asyncio.sleep(0)  # pyatv posts push updates with call_soon

    async def set_state(self, state, state_at, **metadata) -> None:
        def fill(inner):
            inner.playerPath.client.bundleIdentifier = "com.example.movies"
            inner.playerPath.player.identifier = "MediaRemote-DefaultPlayer"
            inner.playbackState = state
            if state_at is not None:
                inner.playbackStateTimestamp = state_at
            if metadata:
                item = inner.playbackQueue.contentItems.add(identifier="item")
                for name, value in metadata.items():
                    setattr(item.metadata, name, value)

        await self.feed(pb.SET_STATE_MESSAGE, fill)

    async def activate(self) -> None:
        def fill(inner):
            inner.client.bundleIdentifier = "com.example.movies"

        await self.feed(pb.SET_NOW_PLAYING_CLIENT_MESSAGE, fill)

    async def update_item(self, **metadata) -> None:
        def fill(inner):
            inner.playerPath.client.bundleIdentifier = "com.example.movies"
            inner.playerPath.player.identifier = "MediaRemote-DefaultPlayer"
            item = inner.contentItems.add(identifier="item")
            for name, value in metadata.items():
                setattr(item.metadata, name, value)

        await self.feed(pb.UPDATE_CONTENT_ITEM_MESSAGE, fill)


MOVIE = dict(title="Movie", playbackRate=1.0, elapsedTime=0.0, elapsedTimeTimestamp=STARTED_AT,
             duration=DURATION)


def read(sample):
    return sample.play_state, sample.position


async def test_messages_heard_before_start_are_read_by_polls_and_the_first_push():
    wire = Wire()
    await wire.activate()
    await wire.set_state(pb.PlaybackState.Paused, PAUSED_AT, **MOVIE)
    assert read(await wire.link.poll()) == ("playing", 600.0)
    pushed = []
    wire.link.start(pushed.append, lambda _error: None)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert [read(s) for s in pushed] == [("playing", 600.0)]


async def test_a_later_real_pause_is_pushed_and_polled_as_paused():
    wire = Wire()
    pushed = []
    wire.link.start(pushed.append, lambda _error: None)
    await wire.activate()
    await wire.set_state(pb.PlaybackState.Paused, PAUSED_AT, **MOVIE)
    assert read(pushed[-1]) == ("playing", 600.0)
    await wire.update_item(elapsedTime=500.0, elapsedTimeTimestamp=STARTED_AT + 500)
    assert read(await wire.link.poll()) == ("playing", 600.0)
    await wire.set_state(pb.PlaybackState.Paused, STARTED_AT + 550,
                         **{**MOVIE, "elapsedTime": 550.0, "elapsedTimeTimestamp": STARTED_AT + 549})
    assert read(pushed[-1]) == read(await wire.link.poll()) == ("paused", 550.0)


async def test_a_pause_that_changes_only_the_state_time_is_seen_by_the_next_poll():
    """pyatv pushes nothing when its own reading is unchanged."""
    wire = Wire()
    await wire.activate()
    await wire.set_state(pb.PlaybackState.Paused, PAUSED_AT, **MOVIE)
    assert read(await wire.link.poll()) == ("playing", 600.0)
    await wire.set_state(pb.PlaybackState.Paused, STARTED_AT + 550)
    assert read(await wire.link.poll()) == ("paused", 0.0)


async def test_a_content_item_update_alone_can_show_that_it_plays():
    wire = Wire()
    await wire.activate()
    await wire.set_state(pb.PlaybackState.Paused, STARTED_AT + 1, **MOVIE)
    assert read(await wire.link.poll()) == ("paused", 0.0)
    await wire.update_item(elapsedTimeTimestamp=STARTED_AT + 2)
    assert read(await wire.link.poll()) == ("playing", 598.0)


async def test_a_pause_without_a_timestamp_forgets_the_old_one():
    wire = Wire()
    await wire.activate()
    await wire.set_state(pb.PlaybackState.Paused, PAUSED_AT, **MOVIE)
    await wire.set_state(pb.PlaybackState.Paused, None)
    assert read(await wire.link.poll()) == ("paused", 0.0)
