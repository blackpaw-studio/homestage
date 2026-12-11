# Shared clock header and live activities

Status: draft, awaiting approval · Mockups: `docs/design/live-activity/` (direction B+)

## Goal

1. Every source draws the same clock header, replacing the per-layout clocks. Any source can turn it off.
2. A live activity (such as rain in the next hour or a live score) appears in a frosted pill beside the clock. When an
   activity starts, the clock slides left to make room. When it ends, the clock slides back to the centre.

## Shared header

- One header painter in `director/card/` owns the clock and the activity pill. The NP, info, delivery, progress and
  stream-overlay layouts stop drawing their own clocks and use it instead. Plain streams get the header too, composited
  through the existing RGBA overlay path.
- Clock: 110 px Inter Semibold, `wall_clock()` text, centred when no activity is showing. Its slot is always as wide as a
  two-digit hour, so the pill never moves when the hour reaches 10:00.
- The header keeps the NP clock's halo for legibility. Each source keeps its own top scrim; the pill brings its own
  backdrop.
- Every layout reserves the same header height for the header. Square NP art moves from `ArtSpec.top` 176 to 184 and
  loses 8 px. The info card's body moves down below the header.
- Per source: a new `clock: bool` field (default `true`) on all three source kinds, editable in the source editor.
  Turning the clock off removes the clock only. Activities still show, and the pill spans the full header width.

## Live activities

- **Model:** an ordered `activities` list in settings, edited on a new web page. List order is priority. Each activity
  has an `id`, a `name`, `enabled`, an HA `entity`, a `template` and optional `active_when` (the existing `ha_state`
  trigger model). A template with a built-in default condition uses it when `active_when` is unset.
- **Selection:** a pure function picks the first enabled activity that is active and has fresh, valid data. Only that
  one shows. Ties never rotate.
- **Templates:**
  - `rain`: reads a minute-by-minute precipitation list from a configurable attribute (default `forecast`), as items of
    `{datetime, precipitation}` in mm/h covering at least the next 60 minutes.
    - Default active condition: precipitation is above 0.1 mm/h at some point in the next 60 minutes.
    - Shows a 60-bar intensity chart and a headline.
    - Headline when rain is coming: `Rain in 12 min · Heavy by 9:45`. When it doesn't fit, it shortens to
      `In 12 min · Heavy by 9:45`, then to `Heavy rain by 9:45`; the intensity is kept.
    - Headline while it is raining: `Rain stopping in 20 min`.
  - `score`: reads a Team Tracker sensor (`team_abbr`, `opponent_abbr`, `team_score`, `opponent_score`, `quarter`,
    `clock`, `team_colors`, `opponent_colors`; state `PRE`/`IN`/`POST`).
    - Default active condition: state is `IN`.
    - Draws one row: `[badge] HAR 3 – 2 SUM [badge] ● P2 12:41`. The score is the largest element, at 52 px.
    - If the row doesn't fit, the secondary text shrinks to 40 px, then the period and clock stack on two lines.
    - When the clock is off, the row can add an optional status attribute (such as "Power play") in gold.
  - `text`: a fixed title, plus a subtitle that is the entity's state, an attribute, or the time since its last change
    (`Open for 14 min`), with an optional icon.
- **Data checks:** an unavailable or unknown entity, a missing attribute, or rain data more than 15 minutes old makes
  the activity inactive. It is never drawn half-rendered. The director logs this once per state change.
- **Freshness:** the header redraws when the selected activity's entity changes, throttled to at most once a second,
  and on the existing minute tick.

## Motion

- When an activity starts or ends, the clock slides between centre and left over 400 ms with an ease-out curve. The
  pill fades and slides in alongside it. Switching from one activity to another cross-fades the pill's contents and
  leaves the clock where it is.
- No teleports: a per-frame trace test asserts that the clock's x position never jumps more than the eased step, and
  that the pill doesn't flicker in and out. The current frame rate must be enough to show the slide; if not, the feed
  renders transition frames for that 400 ms.

## Out of scope

- Setting up the HA side: a minute-by-minute precipitation sensor (Pirate Weather or Tomorrow.io through a REST or
  template sensor) and the Team Tracker HACS integration. This is a separate task in HA; HomeStage only reads entities.
- Rotating or stacking several activities, letting a source opt out of activities, and push APIs.

## Testing

- Unit tests: activity selection (priority, staleness, default conditions) and the rain and score text
  shortening.
- Render tests: the header on every layout, with the clock on and off and each template.
- Motion trace test: the slide in and out.
- Before merge: the B+ mock scenes rendered from production code match the mock sheets.
