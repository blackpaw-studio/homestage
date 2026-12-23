---
title: Header and live activities
description: The clock header, live activities, the Now Playing activity and header position.
sidebar:
  order: 3
---

The header is the clock at the edge of the picture. A **live activity** shows beside it while it has
something to say: rain on the way, a live score, a weather alert, what's playing, your next event. Add them
from the [Gallery](/homestage/tutorials/05-gallery-cards/) or the **Activities** page.

Order on the **Activities** page is priority. The first active activity shows as the island, and the next
as a compact pill beside it. With three or more, the pill takes turns (**Rotate the second every**). You
can have up to 10 activities.

## Several weather alerts

When more than one alert is at or above the activity's **Show from** level, the island takes turns through them,
most severe first, and each title ends in its place, such as **Wind Advisory 2/3**. The next one slides up every
**Rotate the second every** seconds. A new alert more severe than all the others shows at once. The compact pill
doesn't take turns: it shows the most severe alert.

## Now Playing activity

Shows what a paired Apple TV or a Home Assistant `media_player` is playing over other sources: artwork,
title, artist (or season and episode) and a progress bar, while the player plays or is paused.

- The island's outline and bar take their colour from the cover art. Grey or single-tone art keeps the
  default gold. While paused, the bar dims and its fill turns white.
- Without artwork it shows the app icon, or a plain tile.
- The bar is left out when the length isn't known.
- A [Now Playing source](/homestage/tutorials/02-now-playing/) never shows it on itself.

To add it, open the gallery, choose **Now Playing**, turn on **Also show it as a pill over other scenes**
and pick the player. If every player already has a Now Playing rule, there is no switch: pick the player
and **Add** adds the pill. The player is chosen in the gallery, so add this activity from there rather than
from **Add activity**.

## Next up

A countdown to your next calendar event today (an event just after midnight doesn't appear before
midnight). It reads calendar links, CalDAV accounts and Home Assistant calendars. See
[Calendar](/homestage/reference/calendar/).
A card with the agenda layout already says what is next, so this activity never shows over it.

## Header position

Stream sources have a **Header** setting in the source editor: **Top** (the default) or **Bottom**. It
moves the clock and live activities to that edge of the video. In `settings.json` it is the source's
`header_position`.

- Card and Now Playing sources don't have the option.
- A stream with a progress **overlay card** stays at the top, because the panel takes the bottom.
- A change to a source that is already on screen applies the next time it starts.
- The bottom is measured from the 1088 × 1088 square, so on a letterboxed stream with no crop the header
  can sit in the letterbox bar.
