---
title: Seamless switching
description: How HomeStage cuts between sources, and the rotation interval.
sidebar:
  order: 8
---

One AirPlay session stays open for as long as something should play. A new source (a rotation slot,
a take-over, Play now) starts in the background while the current one keeps playing, then cuts in at
a segment boundary: a hard cut, with no clock face between sources. If a source fails, a dark
"Reconnecting…" card naming it fills in while that source is retried. When nothing should play, the
session ends. A session paused by a call ends when the call does, and a new one starts
([When something else uses the HomeView](/homestage/reference/rules/#active-hours-and-priority)). During a switch two ffmpeg processes run for a few seconds. This is always on: the
`hls.seamless_switch` setting from earlier releases is deprecated and ignored (a config that still
sets it loads; `false` logs a warning).

**Rotation interval.** Settings → Rotation interval picks how long each rotating rule holds the
screen: 15 s, 30 s, 1, 2, 5, 10, 15, 30 or 60 min (5 min by default). The setting is stored in
seconds (`rotate_interval_s`, 15 to 3600); a stored value that matches no preset shows as "Custom".
`GET /api/settings` reports it in `info.rotate_interval_effective_s`, which equals the stored value.
The old `rotate_interval_min` is still accepted on PUT and converted (sending both keys is rejected).
