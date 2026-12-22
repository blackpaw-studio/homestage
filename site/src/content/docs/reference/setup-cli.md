---
title: Setup CLI
description: Every `director setup` command, its flags, exit codes and JSON output.
sidebar:
  order: 11
---

`director setup` installs HomeStage one step at a time. It is made for a coding agent following the
[install runbook](https://blackpaw-studio.github.io/homestage/INSTALL_AGENT.md), and works by hand too.

:::note
`setup` ships from the next release, **0.3**. The 0.2 images don't have it.
:::

## Running it

From source, in the checkout:

```sh
.venv/bin/python -m director setup <step>
```

With Docker, before HomeStage is started, from the folder with `docker-compose.yml`:

```sh
docker run --rm --network host --user "$(id -u):$(id -g)" -v "$PWD:/work" -w /work \
  ghcr.io/blackpaw-studio/homestage:0.3 setup <step>
```

With Docker, once it is running:

```sh
docker compose exec director /app/.venv/bin/python -m director setup <step> --config /config/director.yaml
```

`setup <step> --help` prints a step's flags. Flags can't be abbreviated, and none takes a secret.

## Flags every command takes

| Flag | Purpose |
| --- | --- |
| `--json` | Print one JSON object on stdout. Logs go to stderr. |
| `--config PATH` | The director config. Default `config/director.yaml`. |
| `--env-file PATH` | `KEY=value` file with the secrets. Default `.env`; it may be absent. Variables already in the environment win. |

The env file is read as data, never run by a shell, with Compose's quoting. `$` is literal.

## Output

With `--json`, a command prints exactly one object:

```json
{"schema": 1, "step": "ha.check", "ok": false, "data": {},
 "error": {"code": "ha_auth_invalid", "message": "…", "fix": "…"}}
```

| Key | Meaning |
| --- | --- |
| `schema` | Version of this shape, `1`. |
| `step` | The command, dotted: `init`, `pair.start`, `calendars.set`. |
| `ok` | `true` exactly when the exit code is 0. |
| `data` | The command's result, described below. Usually `{}` on failure. |
| `error` | `null` when `ok`. Otherwise a stable `code`, a `message` and a `fix` to pass on to the person (`fix` is `null` for a bug). |

Known secret values are masked in everything written out. Without `--json`, `data` goes to stdout and
the problem and its fix to stderr.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | OK, including "nothing to change" (`data.changed: false`). |
| 2 | The person or the config has to change something. `error.fix` says what. |
| 3 | Something `setup` depends on (director, Home Assistant, receiver) is unreachable. See `error.fix`. |
| 1 | A bug (`internal_error`). The message names only the exception type. |

Any command can also fail with `bad_arguments`, `invalid_env_file` or `invalid_config` (exit 2). Commands
that talk to the running director can fail with `director_unreachable` or `unexpected_director_reply`
(exit 3), and `forbidden_host` (exit 2: add the named host to `allowed_hosts`).

## `setup init`

Writes the director config and creates `.env` with an empty `HOMEVIEW_HA_TOKEN=`.

| Flag | Purpose |
| --- | --- |
| `--target docker\|macos` | Required. Sets the default data and HLS paths: `/data` and `/hls`, or folders in the checkout. |
| `--bind-ip IP` | Required. This host's LAN address, for the web UI and video. |
| `--lat N`, `--lon N` | Required. Your location. |
| `--tz ZONE` | Required. IANA time zone, such as `Europe/London`. |
| `--ha-url URL` | Home Assistant's base URL. Leave out to skip Home Assistant. |
| `--state-path PATH` | Override the state file's path. |
| `--hls-dir DIR` | Override the video segment directory. |
| `--force` | Replace a config that differs, after backing it up. |

`.env` only ever gains missing keys; existing values are never changed. Keep secrets there, not in
`director.yaml`, which is readable by other users.

```json
{"changed": true, "config": "config/director.yaml", "env_file": ".env",
 "added_env_keys": ["HOMEVIEW_HA_TOKEN"], "backup": null}
```

Errors (exit 2): `bad_bind_ip`, `invalid_value`, `config_exists`, `cannot_write`.

## `setup interfaces`

Lists this host's LAN addresses, to choose `--bind-ip` from. It has no flags of its own. The list can
include Docker bridge addresses: pick the one on the HomeView's subnet.

```json
{"interfaces": [{"ip": "192.168.1.10", "prefix": 24, "interface": "eth0"}]}
```

Errors (exit 2): `no_lan_address`.

## `setup ha check`

Connects to Home Assistant once with the configured token.

```json
{"version": "2026.12.1", "auth": "ok", "calendar_count": 3}
```

Errors: `ha_not_configured`, `ha_token_missing`, `ha_auth_invalid`, `ha_refused` (exit 2) and
`ha_unreachable` (exit 3).

## `setup receivers scan`

Finds HomeViews and Apple TVs. The director need not be running.

| Flag | Purpose |
| --- | --- |
| `--ip IP` | Ask this one private IPv4 address instead of using mDNS. |

HomeViews come first:

```json
{"receivers": [{"id": "AA:BB:CC:DD:EE:FF", "name": "Kitchen", "model": "HomeAccessory17,1",
                "ip": "192.168.1.50", "homeview": true}]}
```

Errors: `bad_ip` (exit 2), `scan_failed` and `no_receivers` (exit 3; `data.receivers` is `[]`).

## `setup pair start`

Shows a PIN on the receiver. The director must be running.

| Flag | Purpose |
| --- | --- |
| `--receiver ID` | Required. An `id` from `receivers scan`. |
| `--ip IP` | The receiver's address, when mDNS does not find it. |

```json
{"receiver": {"id": "AA:BB:CC:DD:EE:FF", "name": "Kitchen", "model": "HomeAccessory17,1",
              "ip": "192.168.1.50", "homeview": true},
 "expires_in_s": 120}
```

The session id is kept, owner-only, in `setup-session.json` beside the state file, so `pair finish`
can be a separate run.

## `setup pair finish`

Sends the PIN, plays a test card (about 15 seconds) and saves the receiver.

| Flag | Purpose |
| --- | --- |
| `--pin PIN` | Required. The 4 digits on the receiver's screen. |
| `--bind-ip IP` | The address the receiver fetches video from. Default: the config's, else the one on the receiver's subnet. |

```json
{"changed": true,
 "receiver": {"configured": true, "managed_by_config": false, "name": "Kitchen", "ip": "192.168.1.50",
              "model": "HomeAccessory17,1", "bind_ip": "192.168.1.10", "client_name": "…"},
 "test_card_s": 15,
 "confirm": "ask the user whether the test card appeared; if not, …"}
```

The receiver is saved once the card has played; if nobody saw it, pair again. Any failure after the
PIN is accepted cancels the session, so the next step is a new `pair start`.

Pairing errors, from either command:

| Exit | Codes |
| --- | --- |
| 2 | `managed_by_config`, `busy`, `no_session`, `expired`, `not_paired`, `not_tested`, `receiver_busy`, `bad_pin`, `pin_mismatch`, `bad_ip`, `bad_address`, `no_address` (`data.addresses` lists the choices), `bad_name`, `not_found`, `refused`, `save_failed`, `session_not_saved` |
| 3 | `unreachable`, `test_failed` |

## `setup calendars list`

Lists every calendar in Home Assistant.

```json
{"calendars": [{"entity_id": "calendar.family", "name": "Family"}]}
```

Errors: as `ha check`.

## `setup calendars set`

Chooses the calendars to show, replacing the previous selection. The director must be running. Other
settings are kept.

| Argument | Purpose |
| --- | --- |
| `entity` | One or more calendar entity ids, such as `calendar.family`. |

```json
{"calendars": ["calendar.family"], "changed": true}
```

Errors: as `ha check`, plus `unknown_calendar`, `settings_rejected`, `settings_unreadable`,
`save_failed`, `settings_changed` (exit 2).

## `setup doctor`

Checks the whole install. Every check runs; one that depends on a failed one is skipped.

| Flag | Purpose |
| --- | --- |
| `--play` | If nothing is playing, play on the receiver for one minute. |

```json
{"checks": [{"id": "config", "status": "pass", "message": "config/director.yaml is valid", "fix": null}]}
```

`status` is `pass`, `fail` or `skip`. The ids are `config`, `runtime`, `ha`, `director`,
`receiver_paired`, `receiver_reachable` and `stream`. If anything fails, the error is `checks_failed`,
`data.checks` is still complete, and the exit code is 2 if any failure is yours to fix, otherwise 3.

## `setup service install`

macOS only. Installs a LaunchAgent that runs HomeStage now and at login, and restarts it if it stops.
Running it again restarts the director with the current config and `.env`. It needs `./setup.sh`, a
built web UI, ffmpeg, a valid config, the env file and a logged-in desktop session. The agent holds
paths only, no secrets; logs go to `~/Library/Logs/HomeStage/director.log`.

```json
{"changed": true, "restarted": false,
 "plist": "/Users/you/Library/LaunchAgents/studio.blackpaw.homestage.plist",
 "log": "/Users/you/Library/Logs/HomeStage/director.log", "url": "http://192.168.1.10:8780"}
```

Errors: `not_macos`, `no_home`, `no_venv`, `no_web_build`, `no_ffmpeg`, `invalid_config`,
`no_env_file`, `no_gui_session`, `launchctl_failed` (exit 2) and `launchctl_timeout` (exit 3).

## `setup service uninstall`

Stops and removes the LaunchAgent. Config and data stay.

```json
{"changed": true, "plist": "/Users/you/Library/LaunchAgents/studio.blackpaw.homestage.plist"}
```
