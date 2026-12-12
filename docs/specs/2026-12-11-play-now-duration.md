# Play now for a set duration

Status: draft, awaiting approval

## Goal

A Home Assistant automation (doorbell press, motion, a car arriving) can put a source on the TV for N minutes with one
HTTP call, with no rule set up for it. When the time is up, the TV goes back to whatever the rules say.

## API

- `POST /play-now` accepts an optional `duration_min` beside `source_id`: a strict integer from 1 to 720. 720 is
  `MAX_CAP_MIN` in `director/rules.py`, the cap state rules already use. Booleans, floats, strings and out-of-range
  values return 400 with the existing error shape. Leaving it out, or sending `null`, means 60, which is today's
  `PLAY_NOW_DURATION`.
- A body with no `source_id` still means the default source, as it does today.
- Nothing else about the endpoint changes: unknown keys are still rejected, and the content-type check and the
  404/409 errors stay as they are.

## Runner semantics

- `Manual` ends at `now + duration`. Nothing else about arbitration changes: manual still outranks rules and rotation,
  and still ignores active hours, skip-today and `enabled=false`.
- **Same source already playing or starting under manual:** `until` becomes the later of the current `until` and
  `now + duration`. A short push never cuts an earlier long play-now short, and repeated pushes (motion firing again)
  keep it on screen.
- **Different source:** the new manual replaces the old one with the given duration, as today.
- `/status` `current_window.until` reflects the duration. No new status fields.

## Home Assistant

- Add a README section with a `rest_command` example (`method: post`, `content_type: application/json`, a payload
  with `source_id` and `duration_min`) and an automation calling it. It notes that the URL host must be the bind IP or
  appear in `allowed_hosts`.

## Out of scope

- A duration control in the web UI. The Dashboard's Play now keeps 60 min.
- Taking the TV from another AirPlay sender. If the receiver is busy, the push is dropped as it is today
  (`BUSY` → treated as a takeover).
- Restoring an earlier manual play after the push ends, a dedicated `/trigger` endpoint, webhooks, and an HA custom
  component.
- Persisting manual play across a director restart.

## Testing

- API schema (`tests/test_api_v2.py`): `duration_min` is accepted at 1 and 720 and rejected at 0, 721, a float, a
  bool, a string and with an unknown extra key. When omitted it defaults to 60.
- Runner (`tests/test_runner.py`, `FakeClock`):
  - a push with duration ends at `now + d` and rules resume
  - the same source extends to the later `until` and never shortens it
  - a different source replaces the current one
- Done means a real `rest_command`-style curl against prod shows the source and the TV returns to the rules after the
  duration, per the Play-now smoke rule.
