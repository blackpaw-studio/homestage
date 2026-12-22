---
title: Security
description: What HomeStage trusts and what it exposes.
sidebar:
  order: 2
---

- The web UI and API have **no authentication**. Keep them on a trusted LAN. `api.bind_ip` and
  `hls.bind_ip` must be private or loopback addresses, and wildcards such as `0.0.0.0` are refused.
  Never expose the port to the internet.
- The API answers only to the Host headers in `allowed_hosts`, as a guard against DNS rebinding.
  The default is the API address and localhost. Add your reverse-proxy name if you use one.
- Pairing credentials control the HomeView. They stay in the data volume. Treat them as secrets,
  and never commit them.
- The map key and the Home Assistant token come from the environment, or from Settings for the map
  key. They are never returned by the API.
- Calendar links and CalDAV passwords are stored in plain text in the settings file (mode `0600`) and
  are never returned by the API. Outbound calendar requests follow the
  [address rules](/homestage/reference/calendar/#address-rules).
- Outbound requests: the map provider you configure, Home Assistant, your calendar links and CalDAV
  servers, and, for app icons,
  `itunes.apple.com` (the bundle id of an app that is playing, plus the App Store country) and its
  image host `mzstatic.com`. Uploaded icons never leave the machine.
