---
title: Play now from Home Assistant
description: Put a source on the HomeView from a Home Assistant automation or dashboard button.
sidebar:
  order: 8
---

`POST /play-now` puts one source on the HomeView for a set time, above every rule. Home Assistant can call it from an
automation (a doorbell, a motion sensor) or from a dashboard button. It is HomeStage's own endpoint, not a Home Assistant service, so you wire it up with
a `rest_command`.

## You'll need

- HomeStage running and paired with your HomeView ([First run](/homestage/tutorials/01-first-run/)).
- Home Assistant on the same network. It doesn't need to be connected to HomeStage for this, so `ha.url` can be unset.
- HomeStage's address and port: `api.bind_ip` and `api.port` (`8780` by default). The examples use `198.51.100.10:8780`.
- The id of a source to play. Open **Sources**, then the source: the id is the end of the address, as in `#/sources/camera`.

## Steps

1. **Try Play now in the web UI first.** On the dashboard press **Play now**. A menu titled **Play a source now** lists your
   sources. Pick one and it plays at once. The menu's footer says **Plays above every rule for 60 min, or until you stop it.**
   If the button is off, the dashboard says **Set up your HomeView first**.

   ![The dashboard with the Play a source now menu open, listing Camera and Nursery](../../../assets/screenshots/t08-play-now-menu.png)

2. **Call the API from a shell.** Use your own `api.bind_ip`, and a source id from the step above:

   ```sh
   curl -X POST http://198.51.100.10:8780/play-now \
     -H 'Content-Type: application/json' \
     -d '{"source_id": "camera", "duration_min": 2}'
   # {"ok": true, "status": {...}}
   ```

   The body takes two keys, and both are optional:

   | Key | Meaning |
   |---|---|
   | `source_id` | The source to play. Left out, HomeStage plays the source of the first enabled rule, or else your first source. |
   | `duration_min` | A whole number of minutes, 1 to 720. Left out, it is 60. A string or a decimal is refused. |

   With no body at all, you get the defaults. Any other key is refused.

3. **Add a `rest_command` to Home Assistant.** In `configuration.yaml`:

   ```yaml
   rest_command:
     homestage_play_now:
       url: http://198.51.100.10:8780/play-now
       method: post
       content_type: application/json
       payload: '{"source_id": "{{ source_id }}", "duration_min": {{ duration_min | int(60) }}}'
   ```

   Restart Home Assistant. The action `rest_command.homestage_play_now` now exists. `content_type` is required: a body
   sent as anything but `application/json` is refused.

4. **Call it from an automation.**

   ```yaml
   automation:
     - alias: Doorbell on the TV
       triggers:
         - trigger: state
           entity_id: binary_sensor.doorbell
           to: "on"
       actions:
         - action: rest_command.homestage_play_now
           data:
             source_id: camera
             duration_min: 2
   ```

   This uses the `triggers:` and `actions:` syntax of Home Assistant 2024.10 and later.

5. **Or from a dashboard button.** Add a button card:

   ```yaml
   type: button
   name: Camera on the TV
   icon: mdi:television-play
   tap_action:
     action: perform-action
     perform_action: rest_command.homestage_play_now
     data:
       source_id: camera
       duration_min: 10
   ```

## How it behaves

- When the time is up, the rules take over again. **Stop** on the dashboard ends it sooner.
- A push for the source that is **already playing** only extends it: the end becomes the later of the old and new times,
  so a motion sensor that fires every few seconds keeps it on screen, and a shorter push never cuts it short.
- A push for **another source** replaces what is playing, and the new time starts then.

## Errors

A failed call returns `{"error": "<code>"}`.

| Status | Code | Why |
|---|---|---|
| 404 | `unknown_source` | No source has that `source_id`. |
| 409 | `no_source` | No `source_id` was given and there is no source at all. |
| 409 | `receiver_not_ready` | No HomeView is set up, or setup is running. |
| 400 | `bad_json` | The body isn't valid JSON. |
| 400 | `bad_body` | The body isn't an object, has a key other than `source_id` and `duration_min`, or has a bad value. |
| 415 | `unsupported_media_type` | A body was sent without `Content-Type: application/json`. |
| 403 | `forbidden_host` | The request's Host isn't in `allowed_hosts`. |

## Host and access

HomeStage has no login, and its API answers only to the Host headers in `allowed_hosts`. By default that is `api.bind_ip:port`, plus
`localhost` and `127.0.0.1` on the same port. If Home Assistant reaches HomeStage by a hostname or through a reverse proxy, that name
must be in the list, or you get `forbidden_host`. Setting `allowed_hosts` **replaces** the defaults, so keep them in it, or the web UI and
your other calls are refused too:

```yaml
allowed_hosts: [198.51.100.10:8780, localhost:8780, 127.0.0.1:8780, homestage.example:8780]
```

Keep the port on a trusted LAN: anyone who can reach it can start a scene. See [Security](/homestage/concepts/security/) and the
[configuration reference](/homestage/reference/configuration/).

## What you should see

Run the `curl` or press the button. Within a few seconds the HomeView shows the source, and the response contains `"ok": true`. On the dashboard,
the status card shows it playing, with a **Stop** button. When the time ends, or you press **Stop**, the rules take over.

Related: [Camera pop-up](/homestage/tutorials/03-camera-popup/) starts a camera from a rule instead of an automation, and [Rules](/homestage/reference/rules/) covers the other triggers.
