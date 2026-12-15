# Camera pop-up: implementation plan

Spec: docs/specs/2026-12-15-camera-pop-up.md (source of truth; if this plan disagrees, the spec wins).
Repo root: /Users/evan/.leo/agents/homeview. Branch: feat/camera-popup.

## Verify commands
- Python, targeted: `uv run --frozen pytest -q tests/test_rules.py tests/test_evaluator.py tests/test_runner.py tests/test_ha.py tests/test_settings.py tests/test_api_v2.py tests/test_gallery_fixture.py`
- Python, full (merge gate only): `uv run --frozen pytest -q`
- Web (run from `web/`): `npm run typecheck`, `npx vitest run <files>`, `npm run build`
- Gallery fixture: `UPDATE_GALLERY_FIXTURE=1 npx vitest run src/gallery.fixture.test.ts`, then run without the env var.
- E2E (Playwright 1.64.1 can use the remote server; build first): `PW_TEST_CONNECT_WS_ENDPOINT=ws://10.0.2.13:3000/ PW_TEST_CONNECT_EXPOSE_NETWORK='<loopback>' npx playwright test e2e/gallery.spec.ts e2e/<rule spec> --workers=4`

## Design decisions
- **Where fire times live.** The runner owns `self._popups: dict[HaEventTrigger, PopUp]`, in memory only, beside `_ha_history`. It is passed to the pure evaluator as a new `Inputs.popups` field (default `{}`).
  - `PopUp(start, last_fire)`: `start` is the first fire of the current window. Each re-fire moves only `last_fire`.
  - The window ends at `last_fire + show_for_s`. A fire after the window has ended opens a new activation with a new start.
  - Keeping `start` fixed matters: `Desired.key = (rule_id, start, source_id)`, and a new key means stop and start. With a fixed start, a re-fire only extends what is playing.
- **Where fires are detected.** In the HA client, on each live change, not by comparing snapshots in the runner. The runner's queue merges wakeups, so a quick off→on→off between ticks would be lost otherwise.
  - `HaClient` takes a new injected callback, `on_entity_change(entity_id, before: EntityData | None, after: EntityData)`.
  - It is called only from the `"c"` (change) branch of `_apply`, and only when the state string changed.
  - Snapshots never call it: `_seed` from get_states, `"a"` (add) messages (the first subscribe_entities event after connect, reconnect or resubscribe), and `"r"` (remove).
- **Pure fire rule** (in `rules.py`): `HaEventTrigger.fires(before, after) -> bool`.
  - `before is None`, or either state in `{"unknown", "unavailable"}`: no fire.
  - `event.*`: fires when `after.state != before.state`. With `event_types` set, `after.attributes["event_type"]` must also be in the list.
  - `binary_sensor.*`: fires when `after.state == "on"` and `before.state != "on"`.
- **Expiry.** `next_wake` adds each open pop-up's end time as an edge. The runner already sleeps until `next_wake` (`runner.py:462`) on the injected clock, so the window ends on time with no new timer.
- **Arbitration.** In `desired()`, the first eligible `ha_event` rule (rule-list order) is checked before manual. `_eligible_rules` already applies `enabled`, skip-today, active hours, suppression and source existence.
  - `rotation_cursor.holds_screen` also counts an eligible `ha_event` rule.
  - `ha_event` rules never rotate, whatever their `mode`.
  - `_manual` is untouched during a pop-up, because `DesiredChanged` never issues `ClearManual`. So manual comes back on its own if its `until` hasn't passed, and `_prune` drops it if it has.
- **Dropped pop-up** (busy receiver or Stop). `suppression_for` gains an `HaEventTrigger` branch: `Suppression(rule.id, popup.start, next_local_midnight(now))`. It matches only that activation's start, so re-fires inside the same window stay dropped. The next window has a new start and plays.
- **No new `/status` fields.** `_current_dict` falls through to `until_kind: "window"` with `until` set to the window end. `rule_outlook` and `next_fire` treat `ha_event` like a sensor (`at=None`). `_timed_next` must never see it.

## Steps

### 1. Trigger model and validation
- **Files:** `director/rules.py`
  - New `HaEventTrigger` model: `type: Literal["ha_event"]`, `entity_id`, `event_types: tuple[str, ...] | None = None` (1–16 items, each 1–40 characters, non-empty), `show_for_s: StrictInt` (10–600, default 30).
  - A model validator rejects any domain other than `event` or `binary_sensor`, and rejects `event_types` that isn't null on a `binary_sensor`.
  - Add it to the `Trigger` union and to `trigger_to_dict`, as a list or null. Do not add it to `HeldTrigger` or `HELD`.
  - `fires(before, after)` as described in the design decisions.
- **Failing tests** (`tests/test_rules.py`):
  - Validation: bounds (9, 601, a float, a bool), domains (`sensor.x` fails), `event_types` on a `binary_sensor` fails, an empty list fails, 17 items fail, a 41-character string fails, an empty string fails, and a missing `event_types` equals null.
  - Firing, one test each: a new timestamp fires; a type outside the filter doesn't; `unavailable` → `on` doesn't; `before=None` doesn't.
- **Also** (`tests/test_api_v2.py`): a settings PUT with `sensor.x` returns 400 in the existing error shape.

### 2. Evaluator
- **Files:** `director/evaluator.py`
  - `PopUp` dataclass and `Inputs.popups`.
  - `record_fire(popups, rules, entity_id, before, after, now) -> dict`: pure; returns a new map. It keeps only triggers still in the rules and only windows still open, and applies the window-restart rule.
  - `_activation` gains an `ha_event` branch.
  - Update `desired`, `rotation_cursor`, `_rule_edges` / `next_wake`, `suppression_for`, `rule_outlook` and `next_fire`.
- **Failing tests** (`tests/test_evaluator.py`):
  - A fire makes the rule eligible until fire + `show_for_s`.
  - A re-fire inside the window extends `until` and keeps `start` (same `Desired.key`).
  - It is not eligible at expiry, and `next_wake` returns the expiry.
  - A pop-up outranks a live manual and a takeover rule above it in the list.
  - Two eligible pop-ups: list order wins.
  - Once the pop-up expires and manual is still unexpired, `desired` returns manual.
  - Skip-today, active hours and a disabled rule all block it.
  - A dismissed pop-up stays dropped on a re-fire and plays on the next window.

### 3. HA client hook
- **Files:** `director/ha.py`
  - Optional `on_entity_change` constructor argument (default no-op), called per entity from `_dispatch` after `_apply` for `"c"` diffs whose state changed.
  - Its exceptions are caught and logged, as `_notify` does.
- **Failing tests** (`tests/test_ha.py`, using `tests/fake_ha.py`):
  - `FakeHa.change(...)` produces a call with the before and after data, including attributes.
  - The initial connect and subscribe snapshot, a `drop()` and reconnect, and a `set_entities` resubscribe produce no call.
  - An attribute-only diff produces no call.
- **Settings:** `EffectiveSettings.ha_entities()` (`settings.py:106`) also includes `ha_event` entity ids. Test in `tests/test_settings.py`.

### 4. Runner wiring
- **Files:**
  - `director/runner.py`: `_popups`; a new public `ha_entity_changed(entity_id, before, after)` that calls `record_fire` with `self._clock.now()` and then enqueues a re-evaluation; `_inputs()` passes `popups`.
  - `director/__main__.py` `build_ha`: pass `lambda *a: runner and runner.ha_entity_changed(*a)`.
- **Failing tests** (`tests/test_runner.py` Harness with `FakeClock`):
  - A fire plays the camera source.
  - After `show_for_s` on the fake clock, the runner goes back to the previous show, within ≤2 s of fake time and with no extra wake.
  - A Play now interrupted by a pop-up resumes afterwards.
  - A Play now that expired during the pop-up does not resume; the rules decide.
  - A busy start drops the pop-up (no retry storm).
  - The runner starts with no open window: restart loses it.

### 5. Entities endpoint: event_types values
- **Files:**
  - `director/ha.py`: `Entity` gets `event_types: tuple[str, ...] | None`, read in `_entity()` for `event.*` only. Keep strings of ≤40 characters, cap at 64.
  - `director/api_v2.py:458`: the response adds `"event_types"` for entities that have them.
  - `tests/e2e_server.py`: the seed gets an `event.*` entity with `event_types`, a `binary_sensor.*` and a `camera.*`.
- **Failing test** (`tests/test_api_v2.py` or `tests/test_ha.py`): an event entity's types appear; a non-event entity has none; oversized values are filtered.

### 6. Web types and rule editor
- **Files:**
  - `web/src/api.ts`: the `HaEventTrigger` type, the `Trigger` union, and the entity type's `event_types?`.
  - `ruleForm.ts`: `DEFAULT_TRIGGERS.ha_event`, plus validation errors that mirror the server bounds.
  - `ruleText.ts`: `triggerSummary` returns `"<name>: person, 30 s"`, or `"<name>, 30 s"` with no filter; also the detailed text.
  - `ruleFields.tsx`: new `HaEventFields`: `EntityPicker domain={['event','binary_sensor']}`; a multi-select from `event_types`, or free-text chips when there are none, hidden for a binary_sensor; and seconds.
  - `RuleEditor.tsx`: the TYPE list ("HA event") and the field switch.
  - The other switch sites the exploration found: `ruleStatus.ts`, `upNext.ts`, `dashboardModel.ts`, `App.tsx`, `RulesPage.tsx`. `npm run typecheck` finds any it missed.
  - Check that `EntityPicker`'s array `domain` works with the single-domain `DOMAIN_RE` server parameter.
- **Failing tests** (vitest, beside the existing `ruleText` and `ruleForm` tests): the summary text, form validation bounds, and that `event_types` clears when the entity switches to a binary_sensor.

### 7. Gallery: entity input kind, two topics, top insertion, source reuse
- **Files:**
  - `web/src/gallery.ts`:
    - `InputKind` gains `'entity'`.
    - Recipes declare `entityInputs: [{key, label, domains}]`.
    - `GalleryInputs.entities: Record<key, {entity_id, name} | null>`.
    - `missingInput` reports "Pick a camera." and the like.
    - `blockedFor` returns the HA-unavailable reason when `entity` is an input and `!ctx.haConnected`.
    - A `prepend` helper next to `append`, and a `streamFor(s, camera)` reuse lookup.
    - Recipes `doorbell-popup` and `camera-person-popup` (repeatable). The source is `{kind:'stream', camera_entity, crop:null, clock:true}`, named after the camera. The rule uses `newRule` with `event_types` of null or `['person']` and `show_for_s: 30`, and goes in at index 0. `source_id` is the reused id or `predictNewId(...)`.
  - `galleryTopics.ts`: the `INPUT_KINDS` entry and topics "Doorbell" and "Someone at the camera" (repeatable).
  - `TopicPage.tsx`: an `EntityPicker` for each entity input.
  - `galleryBase.ts`: base settings that can hold an existing camera stream for the reuse cases.
- **Failing tests** (`web/src/gallery.test.ts` or the matching file):
  - The recipe output shape for both topics.
  - The rule lands at `rules[0]`, ahead of existing rules.
  - An existing stream with the same `camera_entity` is reused: no new source, and the rule points at its id.
  - Blocked when HA is disconnected.
  - Repeatable: a second camera adds a second entry.
- **Fixture:** add cases in `gallery.fixture.test.ts`, regenerate `tests/fixtures/gallery/recipes.json`, and run `tests/test_gallery_fixture.py`. The server must accept every case, including the reuse case.

### 8. E2E
- **Files:** `web/e2e/gallery.spec.ts`, and a new `web/e2e/rule-ha-event.spec.ts` (or an extension of `smoke.spec.ts`), using the HA seed from step 5.
- **Tests:**
  - Add "Doorbell" through the gallery: one stream source and an `ha_event` rule at the top of the rules list.
  - Open that rule in the editor, change the event types and show-for, save, and check that the summary updates.
- **Verify:** `npm run build`, then the Playwright command above. Every new e2e test must have been seen failing first, against the build without the feature UI.

### 9. Integration gate
- Full Python suite, `npm run typecheck`, the full `npx vitest run`, and the full Playwright run. Check host load first.
- The prod check from the spec runs after deploy, by the orchestrator, not the implementer.

## Risks
- **HA delivery format.** A live event-entity change must arrive as a `"c"` diff carrying the new `s` and `event_type` together. If HA ever sends a live change as `"a"`, it would be missed. Confirm with one real detection during the prod check.
- **Gallery capacity.** `full()` counts `adds.sources = 1` statically. When sources are full but the camera's stream already exists, the topic is blocked even though it would reuse that source. Accepted (rare).
- **HA disconnects mid-window.** The pop-up keeps playing until its window ends, because fire times live on the clock, not in HA. Consistent with the spec.
- **Busy receiver.** The dismissal sends a suppression to persisted state (`Persisted.suppressions`), keyed on a runtime start time. After a restart it matches nothing, so it is harmless, and it is pruned at midnight.

## Resolved questions (orchestrator, 2026-12-15)
1. **Gallery rule name:** the trigger entity's friendly name, clipped to 60 characters.
2. **HA-disconnected reason:** reuse the existing copy at `api.ts:633`, "Home Assistant isn’t connected."
3. **`mode` on an `ha_event` rule:** accepted and ignored; a pop-up always takes over.
