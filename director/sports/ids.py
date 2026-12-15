"""The built-in score entity ids: `sports.<league>_<ESPN team id>`, e.g. `sports.nba_18`.

The ESPN team id is stable where the abbreviation is not (`NY` has been `NYK`). Only these five leagues are valid."""

from __future__ import annotations

import re

LEAGUES = ("nba", "nfl", "mlb", "nhl", "wnba")
SPORTS_DOMAIN = "sports"
# ESPN's path under /apis/site/v2/sports/ for each league.
LEAGUE_PATHS = {"nba": "basketball/nba", "wnba": "basketball/wnba", "nfl": "football/nfl",
                "mlb": "baseball/mlb", "nhl": "hockey/nhl"}
SPORTS_FORM = "a built-in team is sports.<nba|nfl|mlb|nhl|wnba>_<ESPN team id>"
_ID = re.compile(rf"^{SPORTS_DOMAIN}\.({'|'.join(LEAGUES)})_([1-9][0-9]{{0,5}})\Z")


def parse_sports_id(entity_id: object) -> tuple[str, int] | None:
    """`(league, ESPN team id)` for a valid built-in score id, else None."""
    match = _ID.match(entity_id) if isinstance(entity_id, str) else None
    return None if match is None else (match.group(1), int(match.group(2)))


def sports_id(league: str, team_id: int | str) -> str:
    return f"{SPORTS_DOMAIN}.{league}_{team_id}"
