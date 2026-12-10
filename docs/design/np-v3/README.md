# Now Playing card v3: mockups

`mock.py` renders the v3 proposal at 1088 × 1088 with the project's painters, next to what the v2 renderer
draws for the same input. All artwork and app icons are synthetic placeholders drawn by the script.

    uv run --frozen python docs/design/np-v3/mock.py OUT_DIR   # v2-*.png, v3-*.png, contact.png

## States

| | Input | v3 treatment |
|---|---|---|
| a | TV, portrait poster, series + S/E + episode | Poster fills the frame (cover-fit, crop biased to the top), fading down into its own wash; text block over the fade |
| a2 | same | Alternative: the poster framed at the left, with the app row beside its foot |
| b | TV, no art, full metadata | App-icon glow (the icon's hue from top-left), big icon row, series hero, `S2 · E5  Episode` |
| c | Title only (what a title-only app sends today) | Same as b without the detail line; the hero matches a and b |
| c2 | Title only, no icon (sideloaded/TestFlight, nothing uploaded) | No icon: the app name alone at the left margin; neutral glow |
| d | Movie, 16:9 still | v2's top bleed, kept; the bleed now covers any art ≥ 1.3:1, not only 16:9 ± 2 % |
| e | Music, square art | v2 unchanged, apart from the clock and an icon in the app row |
| — | Delivery, Nearby | Same 84 px clock |

## Type and spacing (frame px)

| Element | v2 | v3 |
|---|---|---|
| Clock (shared with delivery) | 64 / 600, baseline 107 | **84 / 600, baseline 121** (cap top stays ~60) |
| App row, with art | 44 / 600 text2, no icon | 52 icon (22.4 % corner, hairline) + 18 gap + 44 / 600 text2 |
| App row, no art | 120 grey tile with a letter, 64 name | 136 real icon + 32 gap + 56 / 600 text2 (the name alone with no icon) |
| Hero, with art | 136/120/104, two lines 104/92 | Same |
| Hero, no art | 168/148/128, two lines 128/112 | 152/136/120, two lines 120/108/96 |
| Detail | 56/50/44 (with art), 64/56/48 (no art) | Same ladders; `S2 · E5` text2, then the episode title in text |
| Bar, times, margins | 956 / 48 @ 1032 / 64 | Unchanged |

## Content rules

- TV (series known): hero = series, detail = `S{n} · E{n}  {episode title}`. The hero therefore never changes
  as metadata arrives (title only → full metadata). Fallbacks: no episode title → `Season 2 · Episode 5`;
  season only (an app that sends `album = "Season N"`) → `Season 2  {episode}`.
- A player app may send title = episode, artist = series and album = "Season N", but no episode number.
  Showing `E5` needs the episode number too: pyatv's `episode_number`, or the number added to the album string.
- Music and film: v2's title over `artist · album`.
- Icon: an iTunes lookup by bundle id, then a per-app icon uploaded in Settings, else none: the app name stands alone at
  the left margin. The no-art glow takes its hue from the real icon shown; a grey icon, or no icon, gives a neutral
  glow.
