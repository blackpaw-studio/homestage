---
title: Play now from Home Assistant
description: Trigger Play now from automations and dashboards.
sidebar:
  order: 8
---

Draft: this page is being rewritten as a step-by-step tutorial.

## Draft (from README)

### Play now from Home Assistant

`POST /play-now` puts a source on the TV for a set time, above every rule. `duration_min` is a whole
number of minutes from 1 to 720 and defaults to 60. When it ends, the rules take over again. A push
for the source that is already playing only ever extends it, so a motion sensor that fires repeatedly
keeps it on screen. A push for another source replaces the current one.

```yaml
# configuration.yaml
rest_command:
  homestage_play_now:
    url: http://192.0.2.10:8780/play-now
    method: post
    content_type: application/json
    payload: '{"source_id": "{{ source_id }}", "duration_min": {{ duration_min | int(60) }}}'
```

```yaml
# automation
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

To check it from a shell first (use your `api.bind_ip` and the id of one of your sources; with no
body it plays the default source for the default length):

```sh
curl -X POST http://192.0.2.10:8780/play-now \
  -H 'Content-Type: application/json' \
  -d '{"source_id": "camera", "duration_min": 2}'
# {"ok": true, "status": {...}}
```

Errors come back as `{"error": "<code>"}`: `unknown_source` (404), `no_source` and
`receiver_not_ready` (409), `bad_body` or `bad_json` (400). A request whose Host isn't allowed gets
`403 {"error": "forbidden_host"}`, for example when you call it by a hostname or address that
isn't in the list.

The URL's `host:port` must be in `allowed_hosts`, or the request is refused. By default that list already
includes `api.bind_ip:port`, plus `localhost` and `127.0.0.1` on the same port.
