---
title: Now Playing
description: Show what an Apple TV or Home Assistant media player is playing.
sidebar:
  order: 2
---

Draft: this page is being rewritten as a step-by-step tutorial.

## Draft (from README)

### Now Playing

A Now Playing source draws what a player is playing, and a Now Playing rule plays while it plays.
Each source and rule picks one player, either **Apple TV** or **Home Assistant media player**.

- **Apple TV.** Add it under Settings → Apple TVs, which pairs it with two on-screen codes.
- **Home Assistant media player.** Pick any `media_player.*` entity, for a Sonos, a Plex client or
  anything else Home Assistant already knows. It needs `ha.url` and a token (see
  [Home Assistant](/homestage/reference/home-assistant/)), and HomeStage follows the entity over Home Assistant's
  websocket, so there is no polling. Artwork is fetched through Home Assistant's own media-player
  proxy, and a player that is unavailable, or Home Assistant being down, draws nothing and matches
  no rule.

The card shows the artwork, the title, and a progress bar with times when the player reports a
duration (without one, it says Live or Paused). For
a TV episode the series is the headline, with the season and episode (`S2 · E5`) and the episode
title below it. Portrait posters fill the whole card (cropped toward the top), and landscape stills from the top. With
no artwork, the card glows in the colour of the app's icon. The clock at the top is 84 px, shared
with the delivery and progress cards.

**App icons.** Each card shows the app that is playing. HomeStage looks the icon up by bundle id
in the iTunes Search API, and caches it on disk. A bundle id without an icon shows the app's name alone, with
no tile, over a neutral glow.

- **Settings → Icon lookup** sets the App Store country (two letters, `us` by default) that apps
  are looked up in.
- **Settings → App icons** lists the apps your players have reported. Upload a PNG or JPEG
  (64 to 2048 px, up to 1 MiB) to replace an icon, or remove the upload to go back to the lookup.
  A Home Assistant player that doesn't report a bundle id (`app_id`) is listed under its own name
  and takes an upload. It is never looked up.
