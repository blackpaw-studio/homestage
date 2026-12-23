# Shared header + live activities: mockups

`mock.py` renders every source with its real renderer and fixture scene (`tests/np_scenes.py`,
`tests/card_scenes.py`), with that source's own clock suppressed, then paints the proposed shared header over it.
The activity data is fixture data (nothing calls HA). The symbols and team crests are drawn here (`glyphs.py`); no
Apple assets are used.

    uv run --frozen python docs/design/live-activity/mock.py OUT_DIR [DIRECTION ...]   # default: Bplus ios

Outputs: `<dir>-<shot>.png` (1088 × 1088), `contact-<dir>.png` (all 17 shots of one direction), `compare.png`
(B+ vs ios on the same five inputs) and `crops-ios.png` (the ios header at 1:1 frame pixels, including the 12:14
hour rollover). Committed: `shots/compare.png`, `shots/contact-ios.png`, `shots/crops-ios.png`.

| File | What |
|---|---|
| `mock.py` | Sources, shots, sheets, and directions A / B / C / B+ |
| `ios.py` | Direction `ios`: tokens, the island, the rain / score / text templates |
| `glyphs.py` | Symbol-like glyphs (cloud.rain, garage) and the synthetic team crests |
| `prims.py`, `activities.py` | Drawing primitives (incl. tabular figures); activity models and fixtures |

## Proposed: `ios` (Lock Screen clock, Dynamic Island beside it)

Evan's verdict on B+ was "low quality … make it look native iOS". B+'s faults: a cramped pill with tight padding,
mixed baselines, small secondary text, thin noisy rain bars with no time axis, letter-in-circle team badges,
inconsistent margins, and a pill that hugged its content and floated. `ios` rebuilds the header on the HIG rules
below.

- **Idle**: the clock is centred, like the Lock Screen's time.
- **Active**: the clock sits at the 64 px margin, and an *island* fills the rest of the row out to the right margin.
  The island is an opaque black capsule with a key line tinted to its content, which is how the Dynamic Island draws
  in dark mode. Content follows the Live Activity layout: a leading symbol or mark, then leading text, with the
  trailing element at the far end. All of it sits inside a padded inner region, as in the Dynamic Island's expanded
  view.
- **Clock off**: the island runs from margin to margin (64 → 1024).

### HIG rules applied

| Rule (HIG page) | Applied as |
|---|---|
| Keep content snug within a margin concentric to the outer edge; use even, matching margins between rounded shapes and the edge; don't draw to the edge (Live Activities) | The island is a capsule, H 148, radius 74. Ink sits at least 24 px from the top and bottom edges, measured from cap height or descender. Every element, including symbols, crests, text, the chart and its labels, starts at least 62 px from either end. That is the concentric inner radius (74 − 24 = 50) plus 12. `padding.py` measures this on every scene (see *Measured padding*) |
| The Dynamic Island uses a black opaque background; in dark mode a key line appears around it, tinted to your content (Live Activities) | `#000` capsule; 2 px key line inside the edge: blue at 45 % for rain, gold at 40 % for a note, label at 18 % for a score |
| Leading and trailing elements read as one piece of information. Don't leave empty space beside the camera. The expanded presentation keeps compact's relative placement (Live Activities) | Rain: headline leading, chart trailing. Score: away · status · home, mirrored. The island always reaches the right margin, so its right edge sits on the content grid instead of floating |
| Use large, heavier-weight text, medium or above; use small text sparingly (Live Activities, Typography: avoid Light/Thin) | All text is 600, and the score is 700. The type scale is Hero 76/700 · Title 52 · Body 44 · Footnote 40 · Caption 34. Only the chart's axis labels are below 40 |
| Use hierarchy through weight, size and colour; label vs secondaryLabel (Typography, Materials) | Title in label (`#f3f3f3`); detail in secondaryLabel (`#ebebf5` at 60 % over black = `#8e8e93`). No tertiary text, because it's too faint to read across a room |
| Numbers that update use monospaced digits; numeric transitions on score changes (Live Activities) | Scores and the game clock use tabular figures: each digit is centred in a cell as wide as the widest digit. Colons in times sit at the cap centre, as SF's do (and Inter's contextual colon) |
| Logo marks without a container; don't use the whole app icon (Live Activities) | Team marks are bare crests in the team colour (stand-ins for Team Tracker's logo images), not letters in discs |
| Use colour sparingly, with consistent meaning, and never as the only signal (Color) | iOS dark system colours: red `#ff4245` (live), cyan / blue / indigo `#3cd3fe` / `#0091ff` / `#6d7cff` (rain bands), and the app's gold (note accent, "Power play"). Each colour has one meaning, and every colour is paired with a word or a height |
| SF Symbols weights match the adjacent text; palette rendering; outline vs fill; enclosed only for small sizes (SF Symbols) | The symbols are drawn with Inter SemiBold's stem weight (~0.12 em) at 60 px, roughly the "large" scale beside 52 px text. `cloud.rain`-style symbols use palette rendering (cloud in label, drops in blue); the garage is a filled single-colour symbol with negative space. No enclosing circles |
| Animate existing elements to new positions rather than removing and re-adding them; ≤ 2 s; no overlapping during transitions (Live Activities) | See *Motion* below |
| StandBy: Lock Screen presentation scaled 2×, default black background blends with the bezel, standard margins, no graphics to the edge (Live Activities, Widgets) | The island's black matches StandBy's. Its margins and type are StandBy-scaled: 24+ px margins (the Lock Screen's 14 pt is 28 px at 2×), and 52 / 44 px text, above the 34 / 30 px that the Lock Screen's 17 pt headline and 15 pt subhead reach at 2×, to allow for distance |

Sources: HIG [Live Activities](https://developer.apple.com/design/human-interface-guidelines/live-activities),
[Typography](https://developer.apple.com/design/human-interface-guidelines/typography),
[Materials](https://developer.apple.com/design/human-interface-guidelines/materials),
[Color](https://developer.apple.com/design/human-interface-guidelines/color),
[Widgets](https://developer.apple.com/design/human-interface-guidelines/widgets),
[SF Symbols](https://developer.apple.com/design/human-interface-guidelines/sf-symbols). Real activities:
[Apple Sports](https://www.macrumors.com/2024/09/16/apple-sports-app-live-activities/) (mark + score at each end, status
centred, team-colour backgrounds), CARROT Weather's next-hour precipitation activity
([9to5Mac](https://9to5mac.com/2022/10/24/carrot-weather-live-activities/)), and Apple Weather's next-hour chart
(intensity drawn in light / moderate / heavy regions).

**Departures, deliberately.** (1) The island doesn't hug its content. HomeView is a fixed display, not a phone where
the island sits under a camera, so an island anchored to both the clock slot and the right margin reads as part of
the grid. B+'s hugging pill read as floating. (2) Liquid Glass and the standard materials are for controls and the
functional layer. A passive status surface that must stay legible over any camera frame is better served by the
Dynamic Island's opaque black, which needs no blur. (3) The team-colour wash at the island's ends comes from the
Apple Sports Lock Screen activity, not from the Dynamic Island, which is pure black.

### Font: Inter Display (already bundled, OFL 1.1)

SF Pro can't ship in this public repo (Apple's licence). Inter is the closest open neo-grotesque to SF Pro: it was
drawn for screens, with a large x-height, SF-like figures (a flagged `1`, open `4`, round `0`), and similar widths.
Its Display cut is the optical-size twin of SF Pro Display, which iOS uses at these sizes. It is already the
project's face, so the header matches the cards and no new font files are added. I considered Geist (more geometric,
narrower), Figtree and Manrope (rounder, friendlier, less SF), and Roboto Flex (reads as Android); each is further from
SF than Inter. The tracking is 0, which matches SF Pro's table at ≥ 80 pt and is close at 48 pt (+8/1000 em).

Inter has `tnum` and a contextual cap-height colon, but Pillow's basic layout engine (what `director/card/fonts` uses, for
deterministic rasterizing) can't apply OpenType features. `prims.numeric()` therefore lays out tabular figures itself,
one digit per fixed cell, and lifts colons by 0.118 em. The production header painter should do the same.

### Tokens (frame px)

| | |
|---|---|
| Clock | 110 / 600, baseline 140, cap centre 100. Proportional digits, colon lifted. Slot = hour as shown + `:` + 2 widest digits (unchanged rule) |
| Island | 26–174 (H 148, capsule, radius 74), centred on the clock's cap. x0 = slot end + 32; x1 = 1024. Clock off: 64 → 1024 |
| Padding | `INSET_V` 24: least ink inset, top and bottom. `EDGE` 62 = (74 − 24) + 12: every element starts at least this far from either end. 60 px symbols, 64 px crests |
| Two-line block | Title 52 over body 44, cap blocks 16 apart. The ink block (cap top to the body's descender) is centred on the island, giving baselines cy − 10 and cy + 38 |
| Colours | label `#f3f3f3`, secondaryLabel `#8e8e93`, island `#000`, guides `#ebebf5` at 26–38 % |
| Below the header | Header reserve 190 (island bottom + 16); NP square art starts there. A text body's first cap line is at 214 (+24), as the info card's `Laundry` now is |

### Templates

- **Rain**: `Rain in 12 min` (title) over `Heavy by 9:45` (body). "Heavy" is set in the heavy band's colour, and
  this word is the chart's legend. The chart trails the headline:
  - Next-hour intensity as a smooth area: Gaussian-smoothed per-minute mm/h, with dry minutes kept dry so the curve
    starts where the rain does.
  - Its height is band-scaled into even thirds (light < 1 mm/h, moderate < 4, heavy ≥ 4, top at 8), and it is
    filled by height through cyan → blue → indigo.
  - Two dotted guides mark the band boundaries, over a baseline with ticks at +15/+30/+45. The axis labels are
    `Now · 30m · 60m`, or `Now · 60m` when the chart is narrower than the three labels need.
  - Headline tiers, the first that leaves the chart its width: `Rain starting in 12 min` + symbol (chart ≥ 420) →
    `Rain in 12 min` + symbol (≥ 300) → `Rain in 12 min` (≥ 170) → `In 12 min`.
  - With the clock on, every hour lands on `Rain in 12 min` without the symbol, with a 174–244 px chart labelled
    `Now · 60m` (the +30 tick stays). With the clock off, the `cloud.rain` symbol joins it, and the 404 px chart
    gets `Now · 30m · 60m`.
  - While it's raining: `Rain stopping in 20 min`.
- **Score**: `[crest] 3 · ● P2 / 12:41 · 2 [crest]`, mirrored like Apple Sports. This is the HIG's own example
  for a sports activity: "two team logos and the score".
  - The score is 76 / 700 tabular, the largest thing in the island.
  - The status block is centred: a red live dot, `P2` in label over `12:41` in secondaryLabel, both tabular.
  - Each end of the island takes a 34 % wash of its team's colour, fading out by 42 % of the width.
  - With the clock on, the island has no room for abbreviations at the 62 px padding, so the crests carry the teams'
    identity at every hour.
  - Clock off: `HAR` / `SUM` (footnote, secondaryLabel) join the crests. The status reads `● P2  12:41` on one
    line, with the note (`Power play`, gold) below.
- **Text**: the symbol in the note's accent, then the title over the subtitle, both ellipsized.

### Self-critique rounds

1. First render: the type came out smaller than B+'s (48 / 40), which moved away from the brief. At 9:14 the rain
   headline fell to `In 12 min`, losing "rain". The garage read as a drawer, and three dotted guides were busy.
2. The scale went up to 52 / 44 and the guides down to two. Then the score dropped its abbreviations at 9:14 but kept
   them at 7:30, a flip caused by the width of one digit. The rain symbol appeared only at 1:xx.
3. Hero back to 76 and the clearance tuned, so the abbreviations show for every 1–9 hour and drop for 10–12. The rain
   symbol needs a 300 px chart, so it never shows with the clock on. The headline-to-chart gap is 32. Checked across
   all 12 hours.
4. At native pixels the garage's door panels were inset on all sides and still read as a drawer. They now span the
   doorway, which is cut through to the ground.
5. Evan: "the padding is still off, the content is too close to the edge". The same check run on the previous
   commit (`a140541`) measured 19 px of ink inset at the top and 11 px under the body's descender. Content started
   37–42 px from the ends, and the closest ink came 11 px from the curve. There were two candidates for the fix:
   - Step the type down one level (44 / 40 in H 136). Rejected: it fits, but the body drops to 40 px, smaller than
     B+'s 45 px secondary that Evan had already called small. A 44 px title's cap height is ~6 mm on the panel,
     readable to about 2–3 m; 52 px stretches that to about 3 m.
   - Grow the capsule. Chosen: H 148 (+20) keeps 52 / 44 and gives 26 px of ink inset. The end padding follows the
     rule (EDGE 62). The cost is width: with the clock on, the rain axis drops its `30m` label and the score drops
     its abbreviations.
   - A continuous-corner rounded rectangle (radius 48, EDGE 36) kept the width but read as a widget banner, not the
     island, and still put the content 36 px from the corners. The capsule stays.

### Measured padding

`mock.py` prints this table on every run (`padding.py`). It covers each activity scene and the 12:14 rollover. The
ink is the content alone (alpha > 25 %). Top and bottom are measured from the ink to the straight edges. Left and right
are measured from the ink to the island's ends. Curve is the least Euclidean distance from the ink to the capsule's
outline. The rule is top/bottom ≥ 24 and left/right ≥ 62.

| Scene | Top | Bottom | Left | Right | Curve |
|---|---|---|---|---|---|
| Rain · NP poster / delivery / camera (9:14, 7:42, 7:30) | 26 | 26 | 64 | 62 | 25 |
| Rain · camera · 12:14 | 26 | 26 | 64 | 62 | 25 |
| Rain · camera · clock off | 26 | 26 | 67 | 62 | 26 |
| Score · NP landscape / info / camera, and 12:14 | 36 | 37 | 63 | 63 | 36 |
| Score · NP landscape · clock off | 36 | 29 | 63 | 63 | 29 |
| Text · NP square / progress / stream panel | 26 | 26 | 65 | 129–137 | 26 |

All 13 pass. The minimums are 26 top, 26 bottom, 62 sides and 25 to the curve. On `a140541` they were 19 / 11 / 37 / 11.

## Two at once: the primary island and a compact pill

With two or more activities active, the first in list order is the **primary** island, drawn in a shortened form,
and a **compact** pill to its right shows one of the others. With three or more, the compact rotates through the
rest (`compact_rotate_s`, 5–60 s, default 10; set on the Activities page). With one active, the header is exactly
the lone island above.

### Tokens (frame px)

| | |
|---|---|
| Row | The pair shares the lone island's row: clock slot end + 32 (or the margin) to 1024. The compact ends at 1024 and hugs its content; the primary ends `PAIR_GAP` 24 before it. Both are 148 tall, on the island's line |
| Primary | Title 44 over subtitle 40 (`P_TITLE` / `P_BODY`), `P_EDGE` 48 end padding. No leading symbol, except an alert's triangle: 52 px (`P_SYMBOL`) in the severity colour, 18 to the text |
| Compact | Glyph 52 (`C_SYMBOL`), its ink 38 from the left end (`C_LEAD`); 12 to the value (`C_GAP`); value 44 semibold (`C_VALUE`), its ink 42 from the right end (`C_TRAIL`). Glyph-only: a 148 circle with the 60 px symbol. Score: 48 bold numerals (`C_SCORE_PX`), crests 52, crest or numeral ink 38 from both ends |
| Key lines | The compact's in its accent at 40 %; a score compact's in red, its team washes reaching 55 % in |

### Width, in this order

1. Reserve the primary's essentials at pair type, unellipsized: title and subtitle, an alert's triangle, a score's
   crests, scores and live dot.
2. The compact takes its richest tier that fits the rest of the row.
3. If only the glyph-only tier fits, the primary's title may be cut to its floor (80 % of its width, never less than
   its first word and "…") to keep the compact's leanest value tier. An alert title is never cut to make room for the
   compact: the compact goes glyph-only instead. It still ellipsizes when it can't fit even alone.
4. Otherwise the leanest tier. If even that does not fit, the primary is squeezed: the second activity never drops
   silently.
5. With the clock on, the primary fills what is left, docked to the clock. Its extras use the surplus: the rain
   chart (at least 80 px, 24 after the text), then the score's period (`● P2`). With the clock off it never grows
   past its natural width, its content plus the extras that fit, the chart at most 420. The extra width stays
   empty on the left, and the pair stays 24 apart against the right margin. The game clock never shows in a pair.

### Compact tiers, richest first

| template | tiers |
|---|---|
| rain | cloud + `12 min` → `12m` → cloud. Raining with a known stop: `til 9:45` → `9:45` → cloud. Raining all hour: the band word → cloud |
| alert | triangle (severity colour) + short hazard → triangle. Short hazard: drop a trailing Warning, Watch, Advisory, Statement, Emergency or Alert, map a few hazards (Winter Storm → Storm, Flash Flood → Flood, Severe Thunderstorm → T-storm, …), else the last word |
| text | the activity's symbol + its state (`Open`) → symbol |
| score | crest `3 – 2` crest → `3 – 2` with team washes (no glyph-only tier) |

Rain as primary shows its terse head over the band word (`In 12 min` / `Heavy`).

### Motion

Each island is a slot that moves by the lone island's rules, on a damped spring (about 6 % overshoot, within half a
pixel of its target in 550 ms) painted at 30 fps. A move that changes mid-flight keeps the speed it has. The compact is
painted under the primary, and comes and goes as a 148 circle tucked under the primary's right end cap:

- **One to two:** the primary narrows while the compact grows out from under it (its right end stays at 1024) and
  its content fades in. **Two to one** is the primary widening over it: the compact sits hidden under the end cap
  and is dropped when the move ends.
- **Rotation, reorder, or a change of primary with three active:** both slots cross-fade to their new content and
  place on the same spring, so the gap stays exactly 24 unless a move was interrupted with speed in it (it may flex,
  but the islands never overlap). A change of primary with two active
  cross-fades the primary while the compact shrinks back under it.
- The rotation is timed on the director's steady clock; every feed shares one rotation, so they all show the same
  compact.
- **Several weather alerts** take turns in the primary (or lone) island, each for `compact_rotate_s`, most severe
  first; the title ends in its place (`2/3`), never ellipsized. The capsule holds still (in a pair it is sized for
  the widest alert) while the old triangle and text slide up and out and the next slide up from below, clipped to
  the capsule, on the content's fade (no overshoot). Both stay opaque; the key lines cross-fade. A new alert more
  severe than all the others jumps in; one that ends makes way for the next. The compact pill keeps the first.

## What `ios` implies for the spec

1. **Header height**: the reserve is **190** (B+ was ~188), with the island at 26–174 (H 148).
   - NP's square art moves from `ArtSpec.top` 176 to **190**, 16 px clear of the island. Its tile shrinks 14 px,
     because the box is fixed at the bottom.
   - The info card's body starts its first cap line at **214**, 40 px under the island. Before, `Laundry` sat 24 px
     under it.
2. **Surface**: an opaque black capsule with a tinted 2 px key line replaces the frosted pill. It needs no backdrop
   blur.
3. **Width**: the island runs from the clock slot + 32 to the right margin. It does not hug its content.
4. **Numerals**: the header clock lifts its colons. Scores and the game clock use tabular figures, laid out per digit.
5. **Rain**:
   - The headline is two lines (title + body) instead of one with ` · `, and the tiers are as above.
   - The chart is a smoothed area with band-scaled height and colour (the √ scale and 60 bars go), plus a
     `Now · 30m · 60m` axis.
   - The level word is coloured as the legend.
6. **Score**:
   - The layout is mirrored. The "secondary shrinks to 40, then stacks" ladder is replaced by a fixed rule:
     crests + scores with the clock on, abbreviations added with the clock off.
   - Production should read Team Tracker's `team_logo` / `opponent_logo` images (new attributes; cache them). The
     crests here stand in for those. Fallback with no logo: abbreviations only, keeping the colour wash.
7. **Motion** (a damped spring, 550 ms to settle):
   - The clock slides as specified.
   - The island grows out from its leading edge, from a 148 px circle beside the clock to full width, the way the
     Dynamic Island expands. It does not slide in.
   - Content fades in after the shape, on a slower spring (done by 450 ms). When the activity ends the content
     fades out first and the island is dropped as soon as it has narrowed to its circle.
   - Swapping activities crossfades the content, and the key line's tint changes with it.
8. **Type floor**: 40 px everywhere, except the 34 px chart axis.
9. **Padding rule**: ink ≥ 24 px from the island's top and bottom, and ≥ (radius − 24) + 12 from its ends. The
   production render tests should assert it, as `padding.py` does here.

## Earlier directions (A, B, C, B+)

Run `mock.py OUT_DIR A B C Bplus` to render them.

| | Clock | Activity | Header bottom |
|---|---|---|---|
| **A · Compact** | 84 / 600 | Flush on the halo after a 2 px divider; primary 44 px | ~160 |
| **B · Glass** | 110 / 600 | Frosted capsule hugging its content (blur σ 28, bg 0.62, 2 px hairline 0.14); primary 40 px | ~176 |
| **B+ · Glass, large type** | 110 / 600 | B's capsule with C's 52 px type, 14 px padding (capsule 28–172), one-row scorebug; NP square art moved to 184 | ~188 |
| **C · Bold** | 136 / 600 | Flush, no divider; primary 52 px | ~192 |

Shared by all of them, and kept by `ios`:

- One header, painted by the header and not by each layout. Idle centres the clock.
- An active activity moves the clock to the 64 px margin, and the activity starts after the widest-clock slot.
- Only the highest-priority activity shows. The clock-off case spans the full width.
- The NP clock's halo (`CLOCK_HALO`) stays under the clock.

### Still open

1. Does the header own a top scrim on every image source, or does each source keep its own, as mocked? (Less
   pressing now: the island is opaque.)
2. Team logos: fetch Team Tracker's image URLs (network and cache), or ship with abbreviations and the colour wash
   only?
3. The text template leaves the island's right end empty when its title is short. Acceptable, or should the subtitle
   move to the trailing end when it's a duration (`14 min`), as Dynamic Island timers do?
