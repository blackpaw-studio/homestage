# Shared clock header and live activities

Status: draft, awaiting approval · Design: `docs/design/live-activity/` (direction `ios`, README is the visual spec;
its token table and measured-padding rules are normative)

## Goal

1. Every source draws the same clock header, replacing the per-layout clocks. Any source can turn it off.
2. A live activity (for example rain in the next hour or a live score) appears as a Dynamic-Island-style capsule beside
   the clock. When an activity starts, the clock moves from the centre to the left and the island grows out of it.
   When the activity ends, this reverses.

## Shared header

- One header painter in `director/card/` owns the clock and the island. The NP, info, delivery, progress and
  stream-overlay layouts stop drawing their own clocks and use it. Plain streams get the header too, composited
  through the existing RGBA overlay path.
- **Clock:** Inter Display at 110 px, weight 600, using `wall_clock()`. Baseline 140, colon lifted. It is centred when
  idle, and sits at the 64 px margin when an activity is active. It keeps the NP clock's halo for legibility. Each
  source keeps its own top scrim.
- **Header reserve:** 190 px. Square NP art moves from `ArtSpec.top` 176 to 190 and shrinks by 14 px. A text body
  (such as the info card) starts its first cap line at 214.
- **Per source:** a new `clock: bool` field (default `true`) on all three source kinds, editable in the source editor.
  Turning it off removes only the clock. Activities still show, and the island spans 64 → 1024.

## Island

- An opaque `#000` capsule spanning y 26–174 (H 148, radius 74), with a 2 px key line tinted to the content: blue for
  rain, gold for a note, neutral for a score.
- It starts 32 px after the clock slot and runs to x 1024. The slot is as wide as the hour on screen, so the island
  narrows at 10:00. That change animates like every other move (see Motion).
- **Padding** (enforced by a test): ink sits at least 24 px from the top and bottom edges, and every element starts at
  least 62 px from either end.
- **Type:** Inter Display, weight 600 (scores 700), on a 76 / 52 / 44 / 40 / 34 scale. Only the chart axis labels go
  below 40. Scores and the game clock use tabular figures, laid out in fixed digit cells because Pillow can't apply
  OpenType features. Colours: label `#f3f3f3`, secondary label `#8e8e93`.
- **Symbols:** drawn in-house in the style of SF Symbols. No Apple assets, and no SF Pro (it would break the Apple
  licence and this is a public repo).

## Live activities

- **Model:** an ordered `activities` list in settings, edited on a new web page. List order is priority. Each entry
  has `id`, `name`, `enabled`, an HA `entity`, `template`, and an optional `active_when` (the existing `ha_state`
  trigger model). A template's default condition applies when `active_when` is unset.
- **Selection:** a pure function picks the first enabled activity that is active and has fresh, valid data. Only that
  one shows. There is no rotation and no stacking.
- **`rain` template:**
  - Reads a per-minute precipitation list from a configurable attribute (default `forecast`): items of
    `{datetime, precipitation}` in mm/h, covering at least the next 60 minutes.
  - Default active condition: any minute above 0.1 mm/h within 60 minutes.
  - Title over body: `Rain in 12 min` over `Heavy by 9:45`, with "Heavy" in the heavy band's colour. The word
    doubles as the chart's legend.
  - While it is raining, the title reads `Rain stopping in 20 min`.
  - Headline fallbacks, taking the first that leaves the chart its width: `Rain starting in 12 min` plus a symbol →
    `Rain in 12 min` plus a symbol → `Rain in 12 min` → `In 12 min`. The intensity line always stays.
  - **Chart:** a smoothed area (dry minutes stay dry) split into three bands: light below 1 mm/h, moderate below 4,
    heavy from 4 up, with the top of the scale at 8. It is filled cyan → blue → indigo by height. Two dotted band
    guides; ticks at +15/+30/+45. The axis reads `Now · 30m · 60m`, or `Now · 60m` when the chart is narrow.
- **`score` template:**
  - Reads a Team Tracker sensor: `team_abbr`, `opponent_abbr`, `team_score`, `opponent_score`, `quarter`, `clock`,
    `team_colors`, `opponent_colors`, `team_logo`, `opponent_logo`, and state `PRE`/`IN`/`POST`.
  - Default active condition: state is `IN`.
  - Layout, mirrored like Apple Sports: `[logo] 3 · ● P2 / 12:41 · 2 [logo]`.
    - The scores are 76 px, weight 700, tabular.
    - Each end of the island has a wash of the team's colour.
    - Logos are fetched from the `*_logo` URLs and cached. If a logo fails to load, a monochrome crest glyph in the
      team's colour stands in.
  - With the clock on, the team abbreviations are hidden. With the clock off, the abbreviations appear, the status
    goes on one line, and an optional status attribute (for example "Power play") shows below it in gold.
- **`text` template:** a symbol in the accent colour, then a fixed title over a subtitle. The subtitle is the
  entity's state, an attribute, or the time since its last change (`Open for 14 min`). Both lines are ellipsized.
- **Data checks:** the activity counts as inactive, never half-drawn, when:
  - its entity is unavailable or unknown;
  - a required attribute is missing;
  - rain data is more than 15 minutes old.
  The director logs the reason once per state change.
- **Freshness:** the header redraws when the selected activity's entity changes, at most once per second, and on the
  existing minute tick.

## Motion

- **Start:** over 400 ms with ease-out, the clock moves from the centre to the margin while the island grows out of
  the clock side, starting as a 148 px circle. Content fades in over the last 60 %.
- **End:** the same motion in reverse.
- **Switching activities:** the island stays and its content cross-fades. A change in island width (for example at
  the 10:00 rollover) animates over the same 400 ms.
- **No teleports:**
  - A per-frame trace test asserts that the clock's x and the island's edges never jump more than one eased step per
    frame, and that the island never blinks out and back.
  - If the feed's current frame rate can't show the transition, the feed renders transition frames for those 400 ms.

## Out of scope

- HA-side setup: a per-minute precipitation sensor (Pirate Weather or Tomorrow.io through a REST or template sensor)
  and the Team Tracker HACS integration. This is a separate HA task; HomeStage only reads entities.
- Rotating or stacking several activities, letting a source opt out of activities, and push APIs.

## Testing

- **Unit tests:** activity selection (priority, staleness, default conditions), the rain headline fallbacks, the rain
  band and chart scaling, and the score layout rules for clock on and off.
- **Render tests:** the header on every layout, with the clock on and off, for each template. These include a padding
  test that measures the ink insets (≥ 24 top and bottom, ≥ 62 at the ends), as `padding.py` does for the mock.
- **Motion trace test:** the island growing in and shrinking out, and the 10:00 width change.
- **Before merge:** production renders of the mock's scenes match `contact-ios.png`.
