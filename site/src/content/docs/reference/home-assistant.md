---
title: Home Assistant
description: Connect Home Assistant for state rules, cards and cameras.
sidebar:
  order: 4
---

Home Assistant is optional. Set `ha.url` in the config and give HomeStage a long-lived access token
(create one in Home Assistant under your profile, **Security**):

```yaml
ha:
  url: http://192.0.2.20:8123   # your Home Assistant
```

The token goes in the `HOMEVIEW_HA_TOKEN` environment variable:

- **Docker Compose:** add `HOMEVIEW_HA_TOKEN=<token>` to a `.env` file next to `docker-compose.yml`.
- **`docker run`:** add `-e HOMEVIEW_HA_TOKEN` to the command, with the variable set in your shell (or
  use `--env-file`). With a custom name, pass `-e <that name>` instead.
- **From source:** `export HOMEVIEW_HA_TOKEN=<token>` before you start HomeStage.

To use another name, set `ha.token_env` and define that variable the same way. With Compose, put a custom
name in `.env`. Restart HomeStage after changing the token.

This turns on state rules, cards, card replay, camera streams, Home Assistant [calendars](/homestage/reference/calendar/)
and Now Playing from a media player. Without it, state rules never match, camera streams can't start,
Home Assistant calendars stay empty and Home Assistant media players draw nothing. [Calendar links and
CalDAV accounts](/homestage/reference/calendar/) don't need it.
