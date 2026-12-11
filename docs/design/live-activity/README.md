# Shared header + live activities: mockups

`mock.py` renders every source with its real renderer and fixture scene (`tests/np_scenes.py`,
`tests/card_scenes.py`), with that source's own clock suppressed, then paints the proposed shared header over it.
The activity data is fixture data (nothing calls HA). The team monograms and the garage pictogram are drawn here.

    uv run --frozen python docs/design/live-activity/mock.py docs/design/live-activity/shots

Outputs: `<A|B|C|Bplus>-<shot>.png` (1088 × 1088), `contact-<dir>.png` (all 16 shots of one direction) and
`compare.png` (rain over NP, score over NP, text over a card, and clock-off rain, across A / B / C / B+).
Only `shots/compare.png` and `shots/contact-Bplus.png` are committed; run the script to regenerate the rest
into any directory.

## Chosen: B+ (Glass, large type)

Evan picked **B+**: direction B's 110 px clock and frosted capsule (the stream panel's blur and hairline), with the
activity type raised to C's scale (52 px primary) so it reads across the room. The capsule grows to fit.

| | |
|---|---|
| Clock | 110 / 600, baseline 140 (cap top ~60, as in every direction) |
| Capsule | Band 42–158 (centred on the clock's cap), 14 px padding → capsule 28–172. Hugs its content; a rain chart fills the row |
| Type | Primary 52 px; secondary 0.86 × (45 px) |
| Idle | Clock centred |
| Active | Clock at the 64 px margin; the capsule follows directly after the widest-clock slot, left-aligned |
| Clock off | The capsule spans the full header width (64 → 1024) |
| Rain headline | Intensity beats wording. Tiers, first that fits: `Rain starting in 12 min · Heavy by 9:45` → `Rain in 12 min · …` → `In 12 min · Heavy by 9:45` → `Heavy rain by 9:45` → the heads alone. With the clock on, B+ lands on `In 12 min · Heavy by 9:45`; clock off gets the full long form |
| Scoreboard | One row: `[H] HAR  3 – 2  SUM [S]   ● P2 12:41`. The score (52 px bold) is the largest element; monograms (44 px discs) and abbreviations mirror either side. Period and clock are in text, not text2, inside the capsule, so they hold over the bright moon. The first variant that fits wins: abbreviations and status at 45 px, then status at 40, then both at 40, then the status stacked in two lines (`● P2` over `12:41`). With the clock off there's room for the note: `● P2 12:41 · Power play` (note in gold) |
| Header bottom | ~188 (the info card's body shifts to clear it) |

### Collisions checked

- **Square NP art** (`text-np-square`; art top at 176): a first pass at band 36–164 with 12 px padding put the
  capsule's bottom edge on the art's top edge. Band 116 (42–158) with 10 px padding cleared it by 8 px but left
  the headline 10 px from the capsule's top edge, which read cramped. **Chosen:** 14 px padding (capsule 28–172)
  and NP's square art moved down 8 px (`ArtSpec.top` 176 → 184; the mock patches it for B+ only, and the tile
  shrinks by 8 px because its box is fixed at the bottom). The capsule now sits 12 px clear of the art.
  Production change: `ArtSpec.top = 184` in `director/card/np_layout.py`.
- **Info card** (`score-info`): no collision; the body moves down under the header as in the other directions.

## What's decided (from the brief)

- One header, painted by the header and not by each layout. A source can turn the clock off.
- An active HA-driven activity moves the clock to the left margin and shows beside it. Only the highest-priority
  activity shows: no rotation and no stacking.
- Templates: rain next hour, scoreboard, generic text.

## Behaviour shared by all three directions

| | |
|---|---|
| Idle | The clock is centred, at the same cap top (~60 px) as today, so idle NP and delivery barely change |
| Active | The clock sits at the 64 px margin. The activity starts after a slot as wide as the clock's widest value for its hour digits (the info card's `_widest_clock` rule), so it only moves when 9:59 turns 10:00, not every minute |
| Clock off + activity | The activity takes the full 960 px; the rain headline gets its intensity tail back |
| Legibility | The NP clock's halo (`CLOCK_HALO`, blur 14, 0.9) now sits under the whole header: the clock, the activity text and the rain bars. Streams keep the panel overlay's top scrim (0.70 held to row 150, clear by 300). NP keeps its own `TOP_SCRIM` over bleeds |
| Type floor | Activity primary text is 40–52 px, at or above the NP times (48) and the app row (44). The secondary run is 0.86 × that. Nothing in the header goes below 34 px except the monogram letters |
| Motion (not shown) | Idle → active: the clock slides from centre to the margin while the activity fades in behind it (~400 ms ease-out). It reverses when the activity ends. A swap from one activity to a higher-priority one crossfades in place and the clock doesn't move |

### Templates

- **Rain next hour**: a headline (`Rain starting in 12 min`, then ` · Heavy by 9:45` in text2), over a 60-minute bar
  chart. Bar height is the √ of mm/h, capped at 8 mm/h. Bar colour is the intensity band: light < 1 mm/h,
  moderate < 4, heavy ≥ 4. Dry minutes leave the baseline bare, and ticks mark +15, +30 and +45. When it doesn't fit,
  the headline falls back to `Rain in 12 min · Heavy by …`, then drops the tail.
- **Scoreboard** (A / B / C; B+ uses the one-row bug above): a two-row TV scorebug. Each row has a monogram disc in the team colour, the abbreviation and the
  score, with the leader's score in text and the trailer's in text2. A status column follows: a live dot, the period,
  then the game clock.
- **Generic text**: an accent disc with a pictogram, then a title and a detail line, both ellipsized.

## Directions

| | Clock | Activity | Header bottom | Notes |
|---|---|---|---|---|
| **A · Compact** | 84 / 600 (today's NP and delivery size) | Flush on the halo, after a 2 px hairline divider (text at 0.28); band 40–144, primary 44 px | ~160 | No body layout changes. The divider ties the clock to the activity without a surface |
| **B · Glass** | 110 / 600 | A frosted capsule (backdrop blur σ 28 like the stream panel, bg at 0.62, 2 px hairline at 0.14) that hugs its content; band 54–146, primary 40 px | ~176 | The capsule gives text2 a known backdrop, so secondary text stays legible over bright art. It shares the stream panel's material, so it reads as one system |
| **C · Bold** | 136 / 600 (the info card's header size) | Flush, no divider; band 44–176, primary 52 px | ~192 | The most readable from across the room. It needs body changes: NP's square-art top (176) collides with the header (`C-text-np-square`), and the info card's body moves down further |

## Findings worth a look

- `C-score-np-landscape`: text2 (`12:41`) over the pale moon is barely legible even with the halo. A and C both rely
  on the halo alone. B doesn't have the problem. A flush direction would need secondary text in text at reduced
  opacity, or a stronger halo.
- `*-score-info` / `*-idle-info`: the info card loses its 136 px title-row clock. Its body moves down under the
  header (the mock shifts the rendered body, so its title row now sits just under the header). In production, the
  info layout's box top would move instead.
- The rain chart is the widest template and always fills the space. The scorebug and the note are narrow, so in A
  and C they leave the right half of the header empty; B's capsule makes that read as intentional.

## Decided

Direction B+; idle clock centred; activity left-aligned after the clock; rain keeps intensity over long wording;
with the clock off the capsule takes the full header width.

## Still open

1. Does the header own a top scrim on every image source (NP bleed, delivery map, camera), or does each source keep
   its own scrim, as mocked? (Less pressing in B+: the capsule carries its own backdrop.)
2. Moving NP's square art to 184 also shrinks it 8 px. Fine, or should the text block below give up the 8 px instead?
3. Hour rollover: at 10:00+ the widest-clock slot grows ~45 px and the capsule moves right; the rain row narrows
   (568 px) and stays on `In 12 min · Heavy by …`. Is that move acceptable, or should the slot always reserve two
   hour digits?
4. The scorebug's stacked-status fallback (10:00+ clock, narrower row) breaks the one-row look. Acceptable, or
   should the status drop the period first?
5. `In 12 min` relies on the chart to say "rain". Confirm that reads, or prefer `Heavy rain by 9:45`.
