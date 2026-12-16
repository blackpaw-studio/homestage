---
title: Home Assistant
description: Connect Home Assistant for state rules, cards and cameras.
sidebar:
  order: 4
---

Home Assistant is optional. Set `ha.url` and put a long-lived access token in `HOMEVIEW_HA_TOKEN`
(or in the variable that `ha.token_env` names):

```yaml
ha:
  url: http://192.0.2.20:8123   # your Home Assistant
```

This turns on state rules, cards, card replay, camera streams and Now Playing from a media player.
Without it, state rules never match, camera streams can't start and Home Assistant media players
draw nothing.
