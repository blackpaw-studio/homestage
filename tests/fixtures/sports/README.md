# ESPN fixtures

Public responses from ESPN's unauthenticated site API, recorded once on 2026-12-15 with plain `curl` (no cookies, no
custom headers), then trimmed to a few events each. Nothing here is private.

- Scoreboards: `https://site.api.espn.com/apis/site/v2/sports/<sport>/<league>/scoreboard[?dates=YYYYMMDD]`
- Teams: `https://site.api.espn.com/apis/site/v2/sports/<sport>/<league>/teams?limit=100`

Trimming only removes bulk the parser never reads (links, leaders, odds, broadcasts, statistics, venues, player and
play-by-play data) and keeps the rest of each event as ESPN sent it. Teams files keep four teams each.

| File | Source | Holds |
|---|---|---|
| `nba_post.json` | NBA scoreboard, 2026-12-14 | two finals: NY (away) at HOU, BKN (away) at DET |
| `nba_ot.json` | NBA, `dates=20261213` | an overtime final, LAC at SA |
| `nhl_post.json` | NHL scoreboard, 2026-12-14 | a regulation, a shootout (`Final/SO`) and an overtime (`Final/OT`) final |
| `nfl_post.json` | NFL scoreboard (latest week) | an overtime final and a regulation final |
| `mlb_pre.json` | MLB scoreboard, 2027-02-19 (spring training) | two scheduled games |
| `mlb_post.json` | MLB, `dates=20260927` | an extra-innings final, a nine-inning final, a cancelled game |
| `wnba_pre.json` | WNBA scoreboard, 2027-05-07 | two scheduled games |
| `wnba_post.json` | WNBA, `dates=20260815` | two finals |
| `<league>_teams.json` | teams endpoint | four teams per league |

## Derived fixtures

ESPN has no live game to record on demand, so the in-progress cases are not files. `tests/sports_fixtures.py`
`derive()` copies a recorded event and edits its `status` (state `in`, a period, a clock, a `shortDetail`) or its start
time. Those cases are derived, not recorded: a derived `in` or `pre` event has the structure of a recorded one with
only the status changed.
