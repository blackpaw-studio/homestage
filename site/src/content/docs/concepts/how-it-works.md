---
title: How it works
description: The runner, ffmpeg and the HLS server.
sidebar:
  order: 1
---

```mermaid
flowchart LR
  HA[Home Assistant] -->|states, history| R
  ATV[Apple TV] -->|now playing| R
  Sun[sun, schedule] --> R
  R[Runner: rules → source] --> F[ffmpeg → HLS]
  Cam[camera HLS / RTSP] --> F
  HA -->|camera MJPEG| F
  Cards[card renderer] -->|frames| F
  F --> H[HLS server on hls.bind_ip]
  R -->|AirPlay play URL| HV[HomeView]
  H -->|fetches playlist| HV
```

One Python process (aiohttp) does the work. The runner works out which rule should play from the
sun, the schedule, Home Assistant and the Apple TV. It then starts or stops a session to match,
using a small state machine that owns retries and dismissals. For a stream, ffmpeg remuxes or
re-encodes the source into fMP4 HLS. A card or Now Playing source is rendered with Pillow and fed
to ffmpeg as frames. A camera entity's MJPEG is read from Home Assistant by HomeStage and piped to
ffmpeg; a stream's overlay panel is rendered like a card and composited by ffmpeg over a blurred
patch of the video. HomeStage serves the HLS on its LAN address and tells the HomeView to play it
over AirPlay 2, through a patched pyatv. The same process serves the API and the Preact web UI.
