# Live activities: implementation plan

The spec is the source of truth: `docs/specs/2026-12-10-live-activities.md`. The visual spec is
`docs/design/live-activity/README.md`; its tokens and padding rules are binding.

Commands:
- Python tests: `uv run --frozen pytest -q <files>`.
- Web: `cd web && npm test && npm run typecheck`.
- Card baselines: `uv run --frozen python scripts/card-baselines.py --write`. The orchestrator reviews the baseline PNG
  diff for each milestone.
- The full suite runs once per milestone, at the merge gate.

## Decisions on the plan's open questions (orchestrator, 2026-12-10)

- **Plain streams:** see the user decision recorded with step 2.4.
- **Encoder rate:** decided from the numbers in step 4.1. Prefer a fixed rate during transitions only, if the
  remuxer can switch rate without restarting the stream; otherwise the lowest fixed rate that gives at least 4
  frames in 400 ms. Variable frame rate only if Apple TV playback is verified.
- **Rain staleness:** compare the first forecast item's `datetime` against now, not the entity's last update.
- **Per-template options:** `template` is a discriminated union.
  - `rain`: `attribute`, default `forecast`.
  - `text`: `title`; `subtitle` is one of `state`, `attribute:<name>` or `since_change`; `symbol` comes from the glyph
    set.
  - `score`: `note_attribute`, optional.
- **`active_when`:** evaluate only `entity_id` and `match`. Hold fields are rejected with a validation error.
- **NP idle face:** while the 322 px idle face shows, the shared header draws no clock. The island still shows.
- **Logo hosts:** an allowlist that defaults to ESPN's CDN (`a.espncdn.com`) and can be configured. Every other host
  falls back to the crest glyph.
- **Settings changes:** feeds pick up an edited `activities` list live through a provider, without a restart. Step 3.4
  confirms how in `service.py`.

## Findings that shape the plan

- **Frame rate:** `CARD_FPS = 2` (`director/card/__init__.py:5`).
  - The remuxer re-sends the last frame every 0.5 s (`remuxer.py:466`), and ffmpeg's `-framerate` is fixed for each
    process (`card_argv`, `remuxer.py:143`).
  - A 400 ms motion therefore gets 0 to 1 frames today, so the encoder rate has to rise as well (M4).
- **Render cost:** a full render takes 60 to 170 ms (`feed.py:38`). Transition frames repaint only the 1088×190 header
  strip over a cached frame drawn without the header.
- **Animation path:** `CardFeed` already has one. `RenderResult.animating` re-arms `_dirty` (`feed.py:194`), and
  `motion` is passed back to the renderer on the next frame. `NpFeed` (`np_feed.py`) needs the same wiring.
- **Home Assistant:**
  - State is pushed into `HaClient._data`, and feeds compare snapshots (`feed.py:133`).
  - Only entities listed by `settings.ha_entities()` (`settings.py:92`) are subscribed.
  - `EntityData` has no `last_changed` field.
- **Plain streams** are copied with `-c:v copy` (`remuxer.py:130`) and never overlaid (`remuxer.py:349`). Only the
  libx264 composite path accepts an RGBA overlay.
- **Settings:** the models are Pydantic v2 with `frozen=True` and `extra="forbid"`. A new optional field that keeps its
  value when absent needs no schema bump (precedent: `rotate_interval_s`). The web side has hand-written types in
  `api.ts` and a hash router (`navigation.ts`, `App.tsx:99`).
- **Mock code to promote:** `prims.py`, `glyphs.py`, `ios.py` and `activities.rain_facts/rain_headline` are pure.
  `padding.py` becomes a test helper.

## Target module layout (each 200–400 lines)

- `director/card/header/`:
  - `tokens.py`
  - `type.py`: measure, ellipsize, tabular figures (`numeric`), colon lift
  - `glyphs.py`
  - `clock.py`: slot and pose
  - `island.py`
  - `paint.py`: `paint_header(base, HeaderPose, content) -> Image`
  - `motion.py`
  - `renderer.py`: the `HeaderedRenderer` decorator
  - `templates/{text,rain,score}.py`
- `director/activities/`: `model.py`, `select.py`, `logos.py`.
- Test helpers: `tests/header_scenes.py`, `tests/island_padding.py`, `tests/header_trace.py`.

## M1: Shared header, clock only (shippable)

**1.1 Type primitives.** Promote the `prims` helpers into `header/type.py`.
- Starting test, `tests/test_header_type.py`:
  - every digit cell has the same advance;
  - `12:41` is as wide as `10:00`;
  - the colon's ink centre sits at cap centre, within the lift tolerance.

**1.2 Clock pose.** In `header/clock.py`: `clock_slot(now, tz) -> Slot` (the hour as shown, plus `:`, plus two widest
digits) and `clock_pose(slot, docked) -> ClockPose`.
- Starting test:
  - idle centres on x 544;
  - docked starts at x 64;
  - the 10:xx slot is wider than the 9:xx slot;
  - baseline 140, at 110 px, weight 600.

**1.3 Header painter and decorator.** In `header/paint.py` and `header/renderer.py`: `HeaderedRenderer(inner,
header_source)`.
- Contract: it matches the `Renderer` protocol, caches the inner frame drawn without the header, paints the clock with
  `CLOCK_HALO`, and carries `motion = (inner_motion, header_motion)`.
- Starting test:
  - the clock's ink stays within the band from y 0 to 190;
  - a spy confirms the inner renderer runs once per inner change and never for a repaint of the header alone.

**1.4 Remove the per-layout clocks.** One step per layout. Each starts from a test that the layout emits no clock op
and that its content clears y 190.
- NP: remove `np_layout.clock_op` and change `ArtSpec.top` from 176 to 190. Change `tests/test_np_layout.py:93,208,302`
  to assert that the art top is at or below the header reserve.
- Progress and delivery: remove the `CLOCK` Run.
- Info card: remove the clock in `_header` (`layout.py:311`) and move the first body cap line to y 214.
- Panel overlay: remove `panel_render._clock`.
- Each source keeps its own scrim. Then regenerate the baselines.

**1.5 Wire-up.** Wrap the renderers for `CardFeed` and `NpFeed` in `service.py`.
- Extend `test_np_clock_legibility.py` to cover every layout: the header clock keeps WCAG contrast of at least 3.0 over
  bright art.
- Verify with the M1 tests plus `test_np_layout.py`, `test_np_render.py` and `test_card_*`, and compare the idle scenes
  with `shots/contact-ios.png`.

## M2: Per-source clock toggle and web editor (shippable)

**2.1 Field.** Add `clock: bool = True` to `StreamSource`, `CardSource`, `NowPlayingSource` and their Patch variants
(`rules.py:382–421`).
- Starting test, `tests/test_rules.py`: an absent field reads as `True`, and a `False` value survives a round trip.

**2.2 Clock off.** With `clock=False` the header draws no clock. Once M3 adds the island, it spans x 64 to 1024 in this
case.
- Starting test: no ink in the clock slot.

**2.3 Web.** Update the `api.ts` types and `sourceForm.ts` (`toSourcePayload` and `validateSource`), and add a checkbox
to `SourceEditor.tsx`.
- Starting test, `sourceForm.test.ts`: the payload carries `clock`, and it defaults to `true`.

**2.4 Plain streams.** Evan decided (2026-12-10): plain streams always go through the overlay/composite path
(libx264); no restart-on-change. A feed that draws only the header (`HeaderedRenderer` over a transparent inner frame)
is passed to the composite overlay path.
- Starting test, `tests/test_remuxer.py`: a plain source's argv always includes the overlay input.

## M3: Activity model, selection, settings and web, island, text template (merge; deploy with M4)

**3.1 `EntityData.last_changed`.** Parse `lc` from the compressed events (`ha.py:510,608`).
- Starting test: a state change updates `last_changed`; a change to attributes alone does not.

**3.2 Model.** In `activities/model.py`: `Activity{id, name, enabled, entity, template, active_when: HaStateTrigger |
None}`, where `template` is a discriminated union with the options decided above.
- `SettingsPatch.activities` is optional and keeps its value when absent.
- `_check_activities` requires unique ids and known templates.
- `ha_entities()` includes the activities' entities.
- Starting tests: a round trip; an absent field keeps the stored value; activity entities are subscribed.

**3.3 Selection.** In `activities/select.py`: a pure `select(activities, ha, now) -> Selected | Inactive(reasons)`.
- Reasons: the entity is unavailable or unknown, a required attribute is missing, or the rain data is more than 15
  minutes old.
- A `ReasonLog` logs once each time the reason changes.
- Starting tests:
  - priority order;
  - a disabled entry is skipped;
  - a stale entry falls through to the next one;
  - the default condition applies;
  - the log does not repeat.

**3.4 Feed freshness.** The `CardFeed` and `NpFeed` snapshots include the selected activity's entity. Redraws caused
by activities are throttled to 1 Hz. Edits to the activities list reach running feeds live.
- Starting test, `tests/test_card_feed.py` on `FakeClock`:
  - 10 updates within 1 s produce at most 2 renders;
  - an unrelated entity produces no render;
  - an edited list takes effect without a restart.

**3.5 Island and text template.** In `header/island.py` and `templates/text.py`, promoted from `ios.py`.
- Starting tests:
  - the padding helper finds ink at least 24 px from the top and bottom edges and at least 62 px from the ends, at
    9:14, 10:xx and 12:14, with the clock on and off;
  - the ellipsis works;
  - "Open for 14 min" is computed from `last_changed`.

**3.6 Web Activities page.** Add the `navigation.ts` variant, a case in `App.tsx`, a link in `TopBar` and
`pages/Activities.tsx`.
- The page covers reordering, the enable toggle, `EntityPicker`, the template select with its options, and
  `active_when` (reuse the rule-trigger editor).
- Saves go through `useEditorSave`.
- Starting test, `activitiesForm.test.ts`: the order is kept, duplicate ids are rejected, and the defaults are right.

## M4: Motion (deploy together with M3)

**4.1 Encoder-rate spike.** Measure ffmpeg CPU for `card_argv` at 2, 10 and 15 fps, with variable frame rate as an
option, on Dionysus. Choose `ENCODE_FPS` and keep it separate from the render throttle.
- This step only reports numbers; it has no test.

**4.1 result (measured 2026-12-10, ffmpeg 9.0.2, Dionysus at load ~9, one 12 s run per cell).** CPU is the ffmpeg
process tree as a share of one core, with the header strip changing in every frame (the worst case for a transition).
The `heavy` queue was full of hour-long jobs for the whole session, so these are short direct runs (a few CPU-seconds
each, far under the 2-minute threshold), not the ~2 min of CPU the brief asked for. Treat them as ±5 points.

| path | 2 fps | 10 fps | 15 fps |
| --- | --- | --- | --- |
| `card_argv` (rawvideo on stdin, fixed `-framerate`) | 5 % | 14 % | 24 % (15 % in a shorter run) |
| `card_argv` + `-use_wallclock_as_timestamps 1` + `fps=15` (VFR in, CFR out) | 22 % at a 2 Hz input, 20 % at 15 Hz | | |
| `composite_argv`, overlay pipe rate (1080p source, 30 fps) | 49 % | 54 % | 51 % |

- **Card path:** the cost follows the *encoder's* frame rate, not the input rate. Duplicated frames cost about as much as
  new ones, so the VFR-in/CFR-out variant is no cheaper than a fixed rate.
- **Composite path:** the overlay rate is free. The output is driven by the video's frames (`fps=clip(source_fps,2,30)`),
  the overlay input is timestamped on arrival (`-use_wallclock_as_timestamps 1`), and the difference between 2 and 15 fps
  is inside the noise. Overlay frames can therefore be written only when the header changes, with no restart and
  without changing the output's constant frame rate.
- **Variable frame rate output** (feed `card_argv` by arrival time and let it encode only what arrives) would keep the
  card at about 5 % when idle. Nothing in the code or docs says the Apple TV / AirPlay HLS pipeline tolerates a VFR
  fMP4 stream, and this session could not test one, so it is not used.

**Decision.**
- `ENCODE_FPS = 10`, separate from `CARD_FPS = 2`, which still throttles full renders and is the overlay's idle rate.
  That is the lowest fixed rate that shows 4 frames in a 400 ms transition. Going to 15 fps would give a smoother first
  step (31 % of the travel against 44 % with the quadratic ease-out) for roughly 10 more points of a core; it is a
  one-line change.
- Card, Now Playing and hold streams (`card_argv`) encode at `ENCODE_FPS` all the time: switching a CFR encoder's rate
  needs a restart.
- Composite streams write overlay frames when the feed has painted a new one (at most `ENCODE_FPS` a second) and at
  least every `1 / CARD_FPS`. A transition's steps reach the encoder at the burst rate and nothing costs more at rest.
- Feeds repaint only the header strip, twice per encoded frame (a paint is ~10 ms), while the header is moving. The change that starts a transition
  skips the 1 Hz throttle; updates within an activity keep it.

**4.2 Motion model.** In `header/motion.py`: `HeaderMotion(start, target, t0)`, and a pure `pose_at(motion, now)`.
- A 400 ms ease-out. Content alpha rises over the last 60 %. A new target given mid-motion starts from the current
  pose.
- Starting tests:
  - the start pose is a 148 px circle;
  - the end pose is the full island;
  - the exit reverses the entry;
  - the 9:59→10:00 width change produces a transition;
  - a cross-fade keeps the island's edges fixed.

**4.3 Trace fixture first.** `tests/header_trace.py` scripts rain going off→on→off, the 9:59→10:00 rollover, and a
rain→text swap through a real `CardFeed` on `FakeClock`.
- It records, per frame: `clock_x`, `island_x0/x1`, `visible`, `content_alpha`.
- Invariants:
  - the change per frame is at most the largest eased step;
  - the island never goes visible→hidden→visible;
  - each transition gets at least 4 frames.

**4.4 Burst.** While the header animates, `HeaderedRenderer` reports `animating=True` and repaints only the header
strip. The feed and the remuxer run at `ENCODE_FPS` for those frames.
- Verify: the trace invariants pass, and a real stream capture, inspected at native pixels, shows the motion.

## M5: Rain template

**5.1 Data.** Promote `rain_facts` and `rain_headline` into `templates/rain.py`, and parse the configured attribute.
The default active condition is any minute above 0.1 mm/h within the next 60 minutes.
- Starting tests:
  - band edges at 1, 4 and 8 mm/h;
  - headline tiers by chart width: 420, 300 and 170 px;
  - "Rain stopping in N min" while it rains;
  - less than 60 minutes of data counts as invalid.

**5.2 Chart.** Gaussian smoothing, with dry minutes kept dry. Height is band-scaled and filled from cyan through blue
to indigo. Two dotted guides; ticks at +15, +30 and +45. The axis reads `Now · 30m · 60m`, or `Now · 60m` when the
chart is narrow.
- Starting tests:
  - a dry minute draws no ink;
  - a heavy minute reaches the top third;
  - axis labels never overlap.
- Add the rain scenes to the padding test.

## M6: Score template

**6.1 Layout.** Mirrored, left to right: crest, score, status, score, crest.
- Scores at 76 px, weight 700, tabular figures; a 34 % team-colour wash.
- Clock on: no abbreviations. Clock off: abbreviations, the status on one line, and a gold note.
- Starting tests:
  - scores of 1 and 8 are the same width;
  - abbreviations appear only with the clock off;
  - the padding test passes;
  - a state other than `IN` is inactive by default.

**6.2 Logos.** `activities/logos.py`, modelled on `app_icons/fetch.http_fetch`.
- Fetches use https only, from allowlisted hosts. Limits: 5 MB per download and a 16 MP decode guard.
- An LRU cache, plus a 60 s cache for failures. Fetching happens off the render path.
- Any failure draws the crest glyph.
- Starting test, with a fake fetcher: a failure draws the crest; a later success draws the logo; a host outside the
  allowlist is never fetched.

## Merge gate (once, at the end)

- Run the full `uv run --frozen pytest -q` (under `heavy` if it takes more than 2 minutes) and the web tests.
- Render a production contact sheet and compare it with `shots/contact-ios.png` and `crops-ios.png`.
- Run the M4 motion capture.

## Risks

- **Plain-stream transcoding:** it costs CPU, and HEVC sources lose quality when re-encoded to H.264.
- **Encoder rate:** a higher frame rate raises the cost of every card encode.
- **Baselines:** M1 changes every baseline, so the diffs need careful review.
- **File size:** `np_layout.py` and `layout.py` grow beyond 400 lines unless the clock code moves out of them.
- **Logo fetch:** the logo URLs come from Home Assistant, which makes them a server-side request forgery risk; the
  allowlist mitigates it.
