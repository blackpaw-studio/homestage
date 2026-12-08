"""Now Playing card scenes for the pinned baselines (tests/test_np_render.py, scripts/card-baselines.py).

The items use synthetic placeholder artwork (tests/fixtures/np), run through
the service's artwork decoder as a real frame would be.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import cache
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image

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

    def artwork(self) -> Image.Image | None:
        return None if self.art is None else _artwork(self.art)


@cache
def _artwork(name: str) -> Image.Image | None:
    """Decoded once per run; renderers only read it."""
    return decode_artwork((ASSETS / f"art-{name}.png").read_bytes())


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


def render_np_scene(scene: NpScene, size: int = SIZE):
    """A fresh renderer's frame, so no cached layer carries over."""
    from director.card.np_render import NowPlayingRenderer

    return NowPlayingRenderer(size, TZ).render(scene.state, NOW, artwork=scene.artwork(), device=DEVICE)
