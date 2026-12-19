"""The hub's players as virtual entities: `now_playing.atv_<id>` and `now_playing.ha_<player>`."""

from __future__ import annotations

from datetime import datetime, timezone

from PIL import Image

from director.activities.now_playing_entities import NowPlayingEntities
from director.now_playing_state import NpState

T0 = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
PLAYING = NpState(status="connected", play_state="playing", app_id="com.apple.TVMusic", app_name="Music",
                  title="Blue in Green", artist="Miles Davis", album="Kind of Blue", position=30.0, duration=337.0,
                  artwork_hash="a1", updated_at=T0, media_type="music")


class FakeHub:
    def __init__(self) -> None:
        self.states: dict[str, NpState] = {"living-room": PLAYING, "media_player.kitchen": PLAYING}
        self.names = {"living-room": "Living Room", "media_player.kitchen": "Kitchen"}
        self.art: dict[str, Image.Image] = {}
        self.listeners: dict[int, object] = {}

    def snapshot(self) -> dict[str, NpState]:
        return dict(self.states)

    def state(self, key: str) -> NpState | None:
        return self.states.get(key)

    def artwork(self, key: str) -> Image.Image | None:
        return self.art.get(key)

    def name(self, key: str) -> str | None:
        return self.names.get(key)

    def add_listener(self, listener):
        n = len(self.listeners) + 1
        self.listeners[n] = listener
        return lambda: self.listeners.pop(n, None) and None

    def notify(self, key: str) -> None:
        for listener in tuple(self.listeners.values()):
            listener(key)


def entities(hub: FakeHub | None = None, icon_for=None) -> tuple[FakeHub, NowPlayingEntities]:
    hub = hub or FakeHub()
    return hub, NowPlayingEntities(hub, icon_for=icon_for)


def test_an_apple_tv_is_found_by_its_slug_with_underscores_for_hyphens():
    _, ha = entities()
    got = ha.entity("now_playing.atv_living_room")
    assert got is not None and got.state == "playing"
    assert got.attributes["friendly_name"] == "Living Room"


def test_an_ha_player_is_its_media_player_entity_under_the_now_playing_domain():
    _, ha = entities()
    got = ha.entity("now_playing.ha_kitchen")
    assert got is not None and got.attributes["friendly_name"] == "Kitchen"


def test_an_unknown_player_or_a_malformed_id_is_not_available():
    _, ha = entities()
    assert ha.entity("now_playing.atv_den") is None
    assert ha.entity("now_playing.ha_garage") is None
    assert ha.entity("now_playing.living_room") is None
    assert ha.entity("sensor.living_room") is None


def test_the_state_is_the_play_state_while_connected_and_shown_items_keep_their_look():
    hub, ha = entities()
    cases = {"playing": "playing", "paused": "paused", "seeking": "playing", "loading": "playing",
             "stopped": "stopped", "idle": "idle", "unknown": "idle"}
    for play_state, expected in cases.items():
        hub.states["living-room"] = NpState(status="connected", play_state=play_state, title="x")
        assert ha.entity("now_playing.atv_living_room").state == expected, play_state


def test_a_link_that_is_down_reads_disconnected_whatever_it_last_played():
    hub, ha = entities()
    for status in ("connecting", "needs_repair"):
        hub.states["living-room"] = NpState(status=status, play_state="playing", title="x")
        assert ha.entity("now_playing.atv_living_room").state == "disconnected"


def test_the_item_and_its_clock_reach_the_attributes():
    _, ha = entities()
    a = ha.entity("now_playing.atv_living_room").attributes
    assert (a["title"], a["artist"], a["position"], a["duration"]) == ("Blue in Green", "Miles Davis", 30.0, 337.0)
    assert a["updated_at"] == T0 and a["app_id"] == "com.apple.TVMusic" and a["media_type"] == "music"
    assert a["artwork_hash"] == "a1"


def test_an_unchanged_player_reads_equal_so_the_header_key_holds_still():
    _, ha = entities()
    assert ha.entity("now_playing.atv_living_room") == ha.entity("now_playing.atv_living_room")


def test_artwork_is_a_square_thumbnail_once_it_has_arrived_and_a_listener_looked():
    hub, ha = entities()
    hub.art["living-room"] = Image.new("RGB", (600, 400), (200, 10, 10))
    assert ha.entity("now_playing.atv_living_room").attributes["artwork"] is None  # nothing warmed it yet
    ha.add_listener(lambda: None)  # the header attaching reads every player's artwork on the loop
    art = ha.entity("now_playing.atv_living_room").attributes["artwork"]
    assert art.key == "a1" and art.pixels.width == art.pixels.height <= 256


def test_artwork_arriving_later_reaches_the_entity_with_the_hubs_notification():
    hub, ha = entities()
    seen = []
    ha.add_listener(lambda: seen.append(ha.entity("now_playing.atv_living_room").attributes["artwork"]))
    hub.art["living-room"] = Image.new("RGB", (64, 64), (0, 0, 255))
    hub.notify("living-room")
    assert seen[-1] is not None and seen[-1].key == "a1"


def test_two_thumbnails_of_one_item_are_equal_whatever_their_pixels():
    hub, ha = entities()
    hub.art["living-room"] = Image.new("RGB", (64, 64), (0, 0, 255))
    ha.add_listener(lambda: None)
    first = ha.entity("now_playing.atv_living_room").attributes["artwork"]
    again = type(first)(first.key, Image.new("RGB", (8, 8)))
    assert first == again


def test_the_app_icon_is_offered_as_a_fallback_when_there_is_one():
    icon = Image.new("RGBA", (512, 512), (0, 128, 0, 255))
    asked = []
    hub, ha = entities(icon_for=lambda app_id: asked.append(app_id) or icon)
    ha.add_listener(lambda: None)
    got = ha.entity("now_playing.atv_living_room").attributes["icon"]
    assert asked and asked[0] == "com.apple.TVMusic" and got.pixels.width <= 256


def test_listeners_follow_the_hub_and_detach():
    hub, ha = entities()
    calls = []
    remove = ha.add_listener(lambda: calls.append(1))
    hub.notify("living-room")
    remove()
    hub.notify("living-room")
    assert calls == [1] and not hub.listeners


def test_the_router_sends_the_now_playing_domain_here_and_everything_else_to_home_assistant():
    from director.activities.router import EntityRouter
    from director.ha import NullHa

    hub, ha = entities()
    router = EntityRouter(NullHa(), {"now_playing": ha})
    assert router.entity("now_playing.atv_living_room").state == "playing"
    assert router.entity("sensor.x") is None
    calls = []
    router.add_listener(lambda: calls.append(1))
    hub.notify("living-room")
    assert calls == [1]


def test_the_thumbnail_carries_its_tint_without_changing_what_it_equals():
    hub, ha = entities()
    hub.art["living-room"] = Image.new("RGB", (64, 64), (200, 10, 10))
    ha.add_listener(lambda: None)
    attributes = ha.entity("now_playing.atv_living_room").attributes
    art = attributes["artwork"]
    assert attributes["tint"] == art.tint and art.tint is not None and art.tint[0] > art.tint[1]
    assert art == type(art)(art.key, art.pixels, tint=(1, 2, 3))  # equality (so the header key) is by key only


def test_the_tint_is_none_until_the_art_arrives_and_for_a_gray_cover():
    hub, ha = entities()
    assert ha.entity("now_playing.atv_living_room").attributes["tint"] is None
    hub.art["living-room"] = Image.new("RGB", (64, 64), (120, 120, 120))
    ha.add_listener(lambda: None)
    attributes = ha.entity("now_playing.atv_living_room").attributes
    assert attributes["artwork"] is not None and attributes["tint"] is None


def test_an_app_icon_never_tints():
    icon = Image.new("RGBA", (512, 512), (0, 128, 0, 255))
    hub, ha = entities(icon_for=lambda app_id: icon)
    ha.add_listener(lambda: None)
    assert ha.entity("now_playing.atv_living_room").attributes["tint"] is None
