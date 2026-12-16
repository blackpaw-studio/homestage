---
title: Requirements
description: What you need before installing HomeStage.
sidebar:
  order: 2
---

- An Apple HomeView on the same LAN as the machine that runs HomeStage.
- Docker on **Linux**. The images are `linux/amd64` and `linux/arm64`. The compose file uses
  `network_mode: host`, because the HomeView fetches the stream from HomeStage's own LAN address,
  and host networking doesn't work the same on Docker Desktop. On macOS or Windows, run from
  source: Python 3.12 with [uv](https://docs.astral.sh/uv/), `ffmpeg`, and Node 22 to build the
  web UI (see [Install](/homestage/start-here/install/)).
- Optional:
  - a camera stream URL (HLS or RTSP);
  - Home Assistant, for state rules and cards;
  - an Apple TV, or a Home Assistant `media_player`, for Now Playing;
  - a map-tile API key, for cards with a map.
