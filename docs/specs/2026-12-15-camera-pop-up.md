# Camera pop-up

Status: approved 2026-12-15

## Goal

When a doorbell rings or a camera sees someone, the HomeView shows that camera for a few seconds, then goes back to
whatever it was showing. This can be set up from the gallery in one step, using any Home Assistant `event.*` or
`binary_sensor.*` entity.

## Trigger: `ha_event`

A new rule trigger type:

```
{type: "ha_event", entity_id, event_types: [str] | null, show_for_s: int}
```

- `entity_id` must be in the `event` or `binary_sensor` domain. Any other domain is rejected with the existing
  validation error (422 with a `fields` map).
- `event_types` applies only to `event.*` entities; on a `binary_sensor` it must be `null`. `null` or a missing value
  matches every event type. A list holds 1–16 non-empty strings of at most 40 characters each.
- `show_for_s` is a strict integer from 10 to 600, default 30.

**When it fires**

- **`event.*`:** fires when the entity's state changes to a new timestamp while the director is running. With
  `event_types` set, it also requires the new state's `event_type` attribute to be in the list.
- **`binary_sensor.*`:** fires on a transition from any state to `on`. Staying `on` does not extend the window.
- **Not a fire:** the state seen at startup or on HA reconnect, any transition to or from `unavailable`, and any
  transition to `unknown`. For `binary_sensor.*`, `unknown` → `on` is also not a fire. A stale timestamp or a
  reconnect must never pop up a camera.
- **Is a fire (amended 2026-12-15):** `event.*` going from `unknown` to a timestamp. An event entity that has never
  fired, or that HA reset after a restart, sits at `unknown`, and that first event is a real ring.

**How long it stays eligible**

- After a fire, the rule is eligible for `show_for_s` seconds.
- Another fire while it is eligible restarts the window from that fire.
- The window ends within 2 s of expiry, with no wait for the next periodic evaluation.
- Fire times are runtime state only. A director restart loses any open window.

## Arbitration

- An eligible `ha_event` rule outranks manual Play now as well as every other rule. Among several eligible
  `ha_event` rules, rule-list order wins.
- A manual Play now that a pop-up interrupts is not cancelled. Its `until` keeps counting. If it is still unexpired
  when the pop-up ends, it plays again. Otherwise the rules decide, as today.
- `ha_event` rules follow `enabled`, the rule's active hours and skip-today, as every other rule does.
- If the receiver is busy with another AirPlay sender, the pop-up is dropped, as a takeover is today.
- `/status` reports the pop-up the way it reports any rule-driven show. There are no new status fields.

## Web: rule editor

- The trigger type picker gets an "HA event" option. Its fields:
  - **Entity:** `EntityPicker`, limited to the `event` and `binary_sensor` domains.
  - **Event types:** a multi-select built from the entity's `event_types` attribute when it has one. When it has none,
    it falls back to free-text chips. The field is hidden for `binary_sensor`.
  - **Show for:** a number of seconds, 10–600.
- Rule summaries read, for example, "Navy Yard Smart detection: person, 30 s".

## Web: gallery

- **New input kind `entity`.** It renders `EntityPicker` filtered by domain. A recipe names its domains per input.
- **Topic "Doorbell":**
  - Inputs: the camera (a `camera.*` entity) and the doorbell (an `event.*` or `binary_sensor.*` entity).
  - It adds a stream source `{kind: "stream", camera_entity, crop: null, clock: true}` named after the camera, plus an
    `ha_event` rule with `event_types: null` and `show_for_s: 30`.
- **Topic "Someone at the camera":**
  - Inputs: the camera (`camera.*`) and its detection entity (`event.*`).
  - It adds the same source, plus a rule with `event_types: ["person"]` and `show_for_s: 30`. The types can be edited
    afterwards in the rule editor.
- **Both topics:**
  - Each topic is repeatable, so one entry is added per camera.
  - They insert their rule at the **top** of the rule list, not the end.
  - They reuse an existing stream source with the same `camera_entity` rather than duplicating it.
- Both topics need HA to be connected. When it isn't, they show the existing "needs Home Assistant" reason.

## Testing

- **Python:** one test per behaviour.
  - Validation, including bounds, domains and the `event_types` rules.
  - Firing: a new timestamp fires; a filtered type outside the list doesn't; the startup state doesn't; an
    `unavailable` → `on` transition doesn't.
  - Timing: a window restarts on a re-fire, and expires on an injected clock.
  - Arbitration: a pop-up outranks manual, and manual resumes after it.
- **Web unit:** recipe output, top-of-list insertion, source reuse and the regenerated gallery fixture.
- **E2E:** the "Doorbell" topic is added through the gallery, and the "HA event" trigger can be edited in the rule
  editor.
- **Prod check:** add "Someone at the camera" for the Navy Yard camera, wait for a person detection, confirm the pop-up and the
  return, then delete the rule.

## Out of scope

- Snapshot or info-card pop-ups. Pop-ups show a live camera only.
- HA bus events (`fire_event`) other than event entities.
- Sound or a "who's there" overlay.
- HA-card gallery topics (delivery, appliance progress), which get a separate spec.
