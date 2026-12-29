"""How often a released session may be replaced for free. Pure.

A call ends once, and the show after it plays on. A freeze of our own making that looks like a call would be
held and released again and again, each time with a new session and no retry spent. So after
MAX_SHORT_RELEASES releases in a row of sessions that barely played, the next one counts as a stuck pause.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

MIN_PLAY_S = 60.0  # a session that plays this long at a stretch was fine
MAX_SHORT_RELEASES = 3  # released before that, this many times in a row: free restarts are used up


@dataclass(frozen=True)
class Releases:
    short: int = 0  # releases in a row of sessions that never played steadily
    steady: bool = False  # the open session has played for MIN_PLAY_S at a stretch
    playing_since: float | None = None

    @property
    def exceeded(self) -> bool:
        return self.short > MAX_SHORT_RELEASES

    def opened(self, now: float) -> Releases:
        return replace(self, steady=False, playing_since=now)

    def resumed(self, now: float) -> Releases:
        return replace(self, playing_since=now)

    def stopped_playing(self, at: float) -> Releases:
        """The session paused, or closed, at `at`."""
        if self.playing_since is None:
            return self
        if at - self.playing_since < MIN_PLAY_S:
            return replace(self, playing_since=None)
        return Releases(steady=True)

    def released(self) -> Releases:
        return self if self.steady else replace(self, short=self.short + 1)

    def forgotten(self) -> Releases:
        """A person asked for the screen: whatever happens next starts a new count."""
        return replace(self, short=0)
