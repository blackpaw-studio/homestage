---
title: Sources
description: Three kinds of source (stream, card, Now Playing).
sidebar:
  order: 2
---

A source is what plays. A stream source can also move the clock and live activities to the bottom of the video: see [Header position](/homestage/reference/live-activities/#header-position). There are three kinds:

| Kind | What it shows |
| --- | --- |
| Stream | An HLS or RTSP URL, or a Home Assistant `camera.*` entity. A URL without a crop is copied as-is. With a square crop, it is re-encoded for the 1088 × 1088 screen, and you can drag the crop on a live snapshot. A camera entity is pulled through Home Assistant's MJPEG camera stream (the token stays in HomeStage, never in ffmpeg) and always re-encoded, centre-cropped to a full-height square unless you set a crop on its snapshot. It plays at a constant 5 frames a second; a camera that Home Assistant can only snapshot (some 3D printers' chamber cameras, for one) delivers fewer, so its video moves in steps. Any stream can also take an **overlay card**: a progress card drawn as a frosted panel at the bottom of the video, with the clock at the top, kept current from Home Assistant. Without an end time, the panel keeps its title, details and bar. |
| Card | Drawn by HomeStage from Home Assistant: up to 8 fields (an entity's state or an attribute), one of them highlighted, an optional `image.*` or `camera.*` picture and an optional map. **Info** lays the fields out largest-first. **Delivery** maps order-status values to phases and gives fields the roles of status, ETA, origin and PIN. **Progress** (a washer, an oven, a print job) gives fields the roles of end (a time, or minutes left), start, percent and up to three details, and draws the end time, a bar and the time left; label the end field "Done". A progress card can also take an `image.*` or `camera.*` entity as its backdrop, centre-cropped under a scrim, or cropped to a square you choose in the card editor (the same crop editor a stream uses, over a snapshot of that entity). A camera's snapshot is fetched from Home Assistant every 5 seconds, a "Snapshot 7:29 PM" chip shows when the last one was taken, and if the camera stays unreachable for a minute the card goes back to the plain layout. **Event** is a full-screen, animated celebration card: a birthday, with "Happy Birthday", a name (up to 24 characters) and optionally an age (1 to 120) and the song playing on an Apple TV or a Home Assistant media player. It has no clock, and only weather alerts appear in its header. It takes no title, fields, picture or map. **Briefing** is the [Morning briefing](/homestage/reference/morning-briefing/) card: weather, events and up to 3 Home Assistant items, and it works without Home Assistant. **Fine print** (`event.messages` in the settings) is an optional list of up to 40 messages of up to 100 characters, one per line in the editor. They take turns in small text at the bottom of the card, in order, 12 seconds each, and the song moves up a little to make room; the preview shows the first one. Older versions of HomeStage can't read saved settings that contain an event card or its messages, so back up your settings file before saving one if you might roll back. |
| Now Playing | What a paired Apple TV, or a Home Assistant `media_player`, is playing. See [Now Playing](/homestage/tutorials/02-now-playing/). |

## New Year card

An **Event** card can also count down to the New Year. It is a full-screen picture of a lake at night, with no sound
and no header, so weather alerts don't show on it. It shows:

- a countdown to local midnight on December 31, then each of the last ten seconds as one large number;
- fireworks with "Happy New Year" and the new year's number;
- afterwards, the same greeting without fireworks.

The year is the coming one, and in January the current one. Which of these shows follows two rules:

1. **The entity decides when it has something to say.** Pick an entity, such as an `input_boolean` your own
   automation turns on at midnight. On means celebrate, whatever the time, so turning it on early previews the
   fireworks. Off after on means calm. A preview stopped before midnight doesn't cancel midnight.
2. **Otherwise the clock decides:** countdown before midnight, fireworks for the first minute after it, then calm.
   This is also what happens with no entity, or while it is unavailable or Home Assistant can't be reached. A show
   already started by the entity carries on for up to 3 minutes without word from it.

**Playback delay** (0 to 30 seconds, 5 by default) is how far the picture on the screen trails the clock. The card
draws that much ahead, so midnight is seen at midnight. A change to it applies to a card that is already playing.

In settings the card is `{"type": "new_year", "entity": "input_boolean.new_year", "playback_delay_s": 5}`, with
`entity` set to `null` for none. HomeStage never changes the entity. Versions before this one can't read saved
settings that contain a New Year card.
