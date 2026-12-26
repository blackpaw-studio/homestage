---
title: Environment variables
description: Variables and command-line flags HomeStage reads.
sidebar:
  order: 7
---

HomeStage reads these environment variables. Compose passes the first group through from your
shell or a `.env` file, and only when they are set. From source, nothing reads `.env` unless you pass
`--env-file`. If `ha.token_env` or `map_tiles.key_env` names another
variable, define it in `.env`.

## Set by you

| Variable | Purpose |
| --- | --- |
| `HOMEVIEW_HA_TOKEN` | Home Assistant long-lived access token. The name is overridable with `ha.token_env`. |
| `HOMEVIEW_TILE_KEY` | Map tile API key. Read through the variable named by `map_tiles.key_env`. |
| `HOMEVIEW_CREDS_FILE` / `HOMEVIEW_CREDS` | Pairing credentials, only when `device` is set in the config (see [Managing the receiver from the config file](/homestage/reference/receiver-from-config/)). The file wins when both are set. |

### Troubleshooting

| Variable | Purpose |
| --- | --- |
| `AIRPLAY_MR_SETTLE_S` | Seconds to wait between registering with the HomeView as the now-playing sender and setting up playback, from `0` (off) to `10`; `0.5` by default. Without the wait, the HomeView sometimes accepts a show and stays paused. Each start logs the delay it used on a `URL SETUP answered` line. Restart HomeStage after changing it. |

## Set by the image

| Variable | Purpose |
| --- | --- |
| `HOMEVIEW_VERSION` | The version shown in the UI and API: the release (such as `v0.3.0`), or a short git SHA for a build from `main`. Falls back to the installed package version, then `dev`. |

## Set by HomeStage

`AIRPLAY_CLIENT_NAME` and `AIRPLAY_MR_REGISTER` are set by HomeStage for the patched pyatv. Don't set them yourself.

## Command-line flags

| Flag | Purpose |
| --- | --- |
| `--config PATH` | The YAML config (required). |
| `--check-config` | Validate the config and exit. |
| `--env-file PATH` | Read `KEY=value` lines into the environment before loading the config. Variables already set win; the file must exist. From 0.3. |
| `--web-root DIR` | The built web UI directory (default `/app/web`). The API works without it. |

[`director setup`](/homestage/reference/setup-cli/) has its own flags.
