"""Now Playing card scenes for the pinned baselines (tests/test_np_render.py, scripts/card-baselines.py).

The items use synthetic placeholder artwork and icons (tests/fixtures/np), run through the
service's artwork decoder and the icon store's square PNG as a real frame's would be. The v3
scenes (np-poster … np-movie) are the inputs of the v3 mockup's states (docs/design/np-v3).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import cache
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image

from director.app_icons.image import load_png, to_square_png
from director.now_playing import decode_artwork
from director.now_playing_state import NpState

ASSETS = Path(__file__).parent / "fixtures" / "np"  # synthetic placeholder artwork
NOW = datetime(2026, 12, 7, 2, 14, tzinfo=timezone.utc)  # 9:14 PM in New York
TZ = ZoneInfo("America/New_York")
SIZE = 1088
DEVICE = "Living Room"


@dataclass(frozen=True)
class NpScene:
    state: NpState
    art: str | None = None  # tests/fixtures/np/art-<art>.png
    icon: str | None = None  # tests/fixtures/np/icon-<icon>.png; None: the app has no icon (a monogram)
    device: str = DEVICE  # the player's name, shown when it is idle or down

    def artwork(self) -> Image.Image | None:
        return None if self.art is None else _artwork(self.art)

    def icon_image(self) -> Image.Image | None:
        return None if self.icon is None else _icon(self.icon)


@cache
def _artwork(name: str) -> Image.Image | None:
    """Decoded once per run; renderers only read it."""
    return decode_artwork((ASSETS / f"art-{name}.png").read_bytes())


@cache
def _icon(name: str) -> Image.Image:
    """As the resolver holds it: the stored 512 px square PNG, loaded."""
    with Image.open(ASSETS / f"icon-{name}.png") as image:
        return load_png(to_square_png(image))


TV = NpState(status="connected", play_state="playing", app_id="com.apple.tv", app_name="Apple TV+",
             title="Woe’s Hollow", series="Severance", season=2, episode=4, position=23 * 60 + 14,
             duration=41 * 60 + 2, artwork_hash="tv", updated_at=NOW)
NP_SCENES: dict[str, NpScene] = {
    "np-tv": NpScene(TV, "tv"),
    "np-music": NpScene(NpState(status="connected", play_state="playing", app_id="com.apple.Music", app_name="Music",
                                title="Glass Horizon", artist="The Quiet Hours", album="Low Tide", position=102,
                                duration=231, artwork_hash="music", updated_at=NOW), "music"),
    "np-paused": NpScene(replace(TV, play_state="paused"), "tv"),
    "np-noart": NpScene(NpState(status="connected", play_state="playing", app_id="com.getchannels.app",
                                app_name="Channels", title="The Keeper’s Log", series="Harbor Lights", season=1,
                                episode=3, position=14 * 60 + 2, duration=38 * 60 + 47, updated_at=NOW)),
    "np-long": NpScene(NpState(status="connected", play_state="playing", app_id="com.netflix.Netflix",
                               app_name="Netflix", series="Harbor Lights: The Complete Coastal Chronicles", season=3,
                               episode=11,
                               title="The Night Everyone at the Lighthouse Finally Remembered Why They Came Back",
                               position=5 * 60 + 40, duration=52 * 60 + 10, artwork_hash="long", updated_at=NOW),
                       "long"),
    "np-live": NpScene(NpState(status="connected", play_state="playing", app_id="com.getchannels.app",
                               app_name="Channels", title="Harbor Lights Live", position=0, duration=None,
                               artwork_hash="tv", updated_at=NOW), "tv"),
    "np-idle": NpScene(NpState(status="connected", play_state="idle", updated_at=NOW)),
}

DS9 = "Star Trek: Deep Space Nine"
EPISODE = NpState(status="connected", play_state="playing", app_id="com.example.player", app_name="Example+",
                  series=DS9, season=2, episode=5, title="Cardassians", position=12 * 60 + 40,
                  duration=45 * 60 + 31, media_type="tv", updated_at=NOW)
TITLE_ONLY = replace(EPISODE, series=None, season=None, episode=None, title=DS9, media_type=None)
NP_SCENES |= {
    "np-poster": NpScene(replace(EPISODE, artwork_hash="poster"), "movie", "example"),
    "np-tv-noart": NpScene(EPISODE, icon="example"),
    "np-title-only": NpScene(TITLE_ONLY, icon="example"),
    "np-no-icon": NpScene(TITLE_ONLY),
    "np-movie": NpScene(replace(EPISODE, series=None, season=None, episode=None, title="Metropolis",
                                position=62 * 60 + 10, duration=2 * 3600 + 33 * 60, media_type="video",
                                artwork_hash="still"), "still", "example"),
}

# An HA media player (a Sonos-like speaker): no bundle id, so a synthetic key and the monogram.
NP_SCENES |= {
    "np-ha-music": NpScene(NpState(status="connected", play_state="playing", app_id="ha.kitchen_speaker",
                                   app_name="Kitchen Speaker", title="Tidewater", artist="The Harbor Lights",
                                   album="Low Tide", position=63, duration=241, media_type="music",
                                   artwork_hash="/api/media_player_proxy/media_player.kitchen_speaker?cache=1",
                                   updated_at=NOW), "music", device="Kitchen Speaker"),
}


def render_np_scene(scene: NpScene, size: int = SIZE):
    """A fresh renderer's frame, so no cached layer carries over."""
    from director.card.np_render import NowPlayingRenderer

    icon = scene.icon_image()
    icons = None if icon is None else (lambda _bundle_id: icon)
    return NowPlayingRenderer(size, TZ, icons).render(scene.state, NOW, artwork=scene.artwork(), device=scene.device)
