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
| Card | Drawn by HomeStage from Home Assistant: up to 8 fields (an entity's state or an attribute), one of them highlighted, an optional `image.*` or `camera.*` picture and an optional map. **Info** lays the fields out largest-first. **Delivery** maps order-status values to phases and gives fields the roles of status, ETA, origin and PIN. **Progress** (a washer, an oven, a print job) gives fields the roles of end (a time, or minutes left), start, percent and up to three details, and draws the end time, a bar and the time left; label the end field "Done". A progress card can also take an `image.*` or `camera.*` entity as its backdrop, centre-cropped under a scrim, or cropped to a square you choose in the card editor (the same crop editor a stream uses, over a snapshot of that entity). A camera's snapshot is fetched from Home Assistant every 5 seconds, a "Snapshot 7:29 PM" chip shows when the last one was taken, and if the camera stays unreachable for a minute the card goes back to the plain layout. |
| Now Playing | What a paired Apple TV, or a Home Assistant `media_player`, is playing. See [Now Playing](/homestage/tutorials/02-now-playing/). |
