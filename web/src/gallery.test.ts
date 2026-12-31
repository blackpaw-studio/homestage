import { describe, expect, it } from 'vitest';
import type { Activity, Card, HaStateTrigger, Rule, RulesSettings, Source } from './api';
import { MAX_ACTIVITIES } from './activitiesForm';
import { RECIPES, blockedReason, defaultSource, initialInputs, missingEntity, predictNewId, recipeById, type EntityInput, type GalleryInputs, type Recipe } from './gallery';
import {
  BASE, CAMERA, DELIVERY_INPUTS, FOOD_ORDER_WITH_OPTIONS, FRONT_DOOR_BELL, FRONT_DOOR_CAMERA, FRONT_DOOR_DETECTION, INPUTS, KITCHEN_SPEAKER,
  LIVING_ROOM, NOW_PLAYING_SOURCE, PROGRESS_INPUTS, deepFreeze,
} from './galleryBase';
import { MAX_RULES } from './ruleForm';
import { MAX_SOURCES } from './sourceForm';

const ATV_CTX = { players: [LIVING_ROOM], haConnected: false };
const frozen = <T>(v: T): T => deepFreeze(structuredClone(v));
const recipe = (id: string): Recipe => {
  const r = recipeById(id);
  if (!r) throw new Error(`no recipe ${id}`);
  return r;
};
const built = (id: string, s: RulesSettings = BASE, inputs: GalleryInputs = INPUTS): RulesSettings => {
  const out = recipe(id).build(frozen(s), frozen(inputs));
  if ('blocked' in out) throw new Error(out.blocked);
  return out.settings;
};
const activity = (entity: string, template: Activity['template'], name = 'Item'): Activity =>
  ({ id: null, name, enabled: true, entity, template, active_when: null });
const rule = (name: string, trigger: Rule['trigger'], source_id = 'camera'): Rule =>
  ({ id: name.toLowerCase().replace(/ /g, '-'), name, enabled: true, source_id, trigger, active_hours: null });
const many = <T>(n: number, make: (i: number) => T): T[] => Array.from({ length: n }, (_, i) => make(i));
const withActivities = (n: number): RulesSettings =>
  ({ ...BASE, activities: many(n, (i) => ({ ...activity('weather.other', { type: 'rain', attribute: 'forecast' }, `A${i}`), id: `a${i}` })) });
const withRules = (n: number): RulesSettings =>
  ({ ...BASE, rules: many(n, (i) => rule(`R${i}`, { type: 'sun', event: 'sunset', start_offset_min: -45, end_offset_min: 15 })) });
const withSources = (n: number): RulesSettings =>
  ({ ...BASE, sources: many(n, (i): Source => ({ ...CAMERA, id: `cam-${i}`, name: `Cam ${i}` })) });

const NEW_RULE = { id: null, enabled: true, source_id: 'camera', active_hours: null, mode: 'takeover' } as const;

const NP_ACTIVITY = (entity: string): Activity =>
  ({ id: null, name: 'Now playing', enabled: true, entity, template: { type: 'now_playing' }, active_when: null });

describe('the Now Playing activity recipe', () => {
  it('adds one now_playing activity for the player and nothing else', () => {
    const out = built('now-playing-activity');
    expect(out.activities).toEqual([NP_ACTIVITY('now_playing.atv_living_room')]);
    expect(out.sources).toEqual(BASE.sources);
    expect(out.rules).toEqual(BASE.rules);
  });

  it('reads a Home Assistant player by its object id', () => {
    expect(built('now-playing-activity', BASE, { ...INPUTS, player: KITCHEN_SPEAKER }).activities)
      .toEqual([NP_ACTIVITY('now_playing.ha_kitchen_speaker')]);
  });

  it('is added for a player once it has its activity, and only that player', () => {
    const s = { ...BASE, activities: [NP_ACTIVITY('now_playing.atv_living_room')] };
    expect(recipe('now-playing-activity').added(s, { ...INPUTS, player: LIVING_ROOM })).toBe(true);
    expect(recipe('now-playing-activity').added(s, { ...INPUTS, player: { device_id: 'bedroom' } })).toBe(false);
    expect(recipe('now-playing-activity').build(s, INPUTS)).toEqual({ blocked: 'Now Playing activity is already added.' });
  });

  it('is done when every player has one, and capped by the activities list', () => {
    const ctx = { players: [LIVING_ROOM, KITCHEN_SPEAKER], haConnected: true };
    const one = { ...BASE, activities: [NP_ACTIVITY('now_playing.atv_living_room')] };
    expect(recipe('now-playing-activity').done(one, INPUTS, ctx)).toBe(false);
    expect(recipe('now-playing-activity').done({ ...one, activities: [...one.activities, NP_ACTIVITY('now_playing.ha_kitchen_speaker')] }, INPUTS, ctx)).toBe(true);
    expect(blockedReason(withActivities(MAX_ACTIVITIES), recipe('now-playing-activity'), ATV_CTX)).toBe('Activities are full (10). Remove one to add this.');
    expect(recipe('now-playing-activity').build(BASE, { ...INPUTS, player: null })).toEqual({ blocked: 'Pick a player.' });
  });
});

describe('recipe output', () => {
  it('Team games adds a score activity named after the team', () => {
    expect(built('team-games').activities).toEqual([
      { id: null, name: 'New York Knicks', enabled: true, entity: 'sports.nba_18', template: { type: 'score', note_attribute: null }, active_when: null },
    ]);
  });

  it('Rain adds the built-in rain activity', () => {
    expect(built('rain').activities).toEqual([
      { id: null, name: 'Rain', enabled: true, entity: 'weather.rain', template: { type: 'rain', attribute: 'forecast' }, active_when: null },
    ]);
  });

  it('Severe weather alerts adds an NWS alert activity at Moderate', () => {
    expect(built('alerts').activities).toEqual([
      { id: null, name: 'Weather alerts', enabled: true, entity: 'nws.alerts', template: { type: 'alert', min_severity: 'Moderate' }, active_when: null },
    ]);
  });

  it('Now Playing adds a source and a rule that points at the id the server will give it', () => {
    const out = built('now-playing');
    expect(out.sources.at(-1)).toEqual({ id: null, name: 'Now Playing', kind: 'now_playing', now_playing: { device_id: 'living-room' } });
    expect(out.rules).toEqual([{
      id: null, name: 'Now Playing', enabled: true, source_id: 'now-playing',
      trigger: { type: 'now_playing', device_id: 'living-room', apps: [], hold_after_min: 5, max_min: null },
      active_hours: null, mode: 'takeover',
    }]);
  });

  it('Now Playing on a Home Assistant player keys the source and trigger by entity', () => {
    const out = built('now-playing', BASE, { ...INPUTS, player: KITCHEN_SPEAKER });
    expect(out.sources.at(-1)).toMatchObject({ kind: 'now_playing', now_playing: { entity_id: 'media_player.kitchen_speaker' } });
    expect(out.rules[0]?.trigger).toEqual({ type: 'now_playing', entity_id: 'media_player.kitchen_speaker', apps: [], hold_after_min: 5, max_min: null });
  });

  it('Now Playing skips a taken slug, since the server numbers the new source', () => {
    const taken = { ...BASE, sources: [CAMERA, NOW_PLAYING_SOURCE] };
    expect(built('now-playing', taken).rules[0]?.source_id).toBe('now-playing-2');
  });

  it('Camera when rain is near plays the chosen source', () => {
    expect(built('rain-near').rules).toEqual([{
      ...NEW_RULE, name: 'Rain is near',
      trigger: { type: 'weather', condition: 'rain_within', within_min: 15, hold_after_min: 5, max_min: null },
    }]);
  });

  it('Golden hour uses the default sunset window', () => {
    expect(built('golden-hour').rules).toEqual([{
      ...NEW_RULE, name: 'Golden hour', trigger: { type: 'sun', event: 'sunset', start_offset_min: -45, end_offset_min: 15 },
    }]);
  });

  it('Weekday mornings schedules Monday to Friday in the chosen window', () => {
    expect(built('weekday-mornings', BASE, { ...INPUTS, start: '06:30', end: '08:15' }).rules).toEqual([{
      ...NEW_RULE, name: 'Weekday mornings',
      trigger: { type: 'schedule', days: ['mon', 'tue', 'wed', 'thu', 'fri'], start: '06:30', end: '08:15' },
    }]);
  });

  it('Team game is live adds a sports-trigger rule', () => {
    expect(built('team-live').rules).toEqual([{ ...NEW_RULE, name: 'New York Knicks game', trigger: { type: 'sports', team: 'sports.nba_18' } }]);
  });

  it('appends after what is already there and leaves the rest alone', () => {
    const existing = { ...BASE, rules: [rule('Golden hour', { type: 'sun', event: 'sunrise', start_offset_min: 0, end_offset_min: 30 })] };
    const out = built('team-live', existing);
    expect(out.rules.map((r) => r.name)).toEqual(['Golden hour', 'New York Knicks game']);
    expect(out.sources).toEqual(existing.sources);
    expect(out.activities).toBeUndefined();
  });

  it.each(RECIPES.map((r) => [r.id]))('%s never changes the settings it was given', (id) => {
    expect(() => recipe(id).build(frozen(BASE), frozen(INPUTS))).not.toThrow();
  });
});

describe('camera pop-up recipes', () => {
  const HA_CTX = { players: [], haConnected: true };
  const FRONT_STREAM: Source = { id: null, name: 'Front door', kind: 'stream', camera_entity: 'camera.front_door', crop: null, clock: true };
  const POPUP = { id: null, enabled: true, source_id: 'front-door', active_hours: null, mode: 'takeover' } as const;

  it('Doorbell adds the camera as a stream source and a pop-up rule for every event type', () => {
    const out = built('doorbell-popup');
    expect(out.sources.slice(BASE.sources.length)).toEqual([FRONT_STREAM]);
    expect(out.rules).toEqual([{
      ...POPUP, name: 'Front door doorbell',
      trigger: { type: 'ha_event', entity_id: 'event.front_door_doorbell', event_types: null, show_for_s: 30 },
    }]);
  });

  it('Someone at the camera filters on person detections', () => {
    expect(built('camera-person-popup').rules).toEqual([{
      ...POPUP, name: 'Front door Smart detection',
      trigger: { type: 'ha_event', entity_id: 'event.front_door_smart_detection', event_types: ['person'], show_for_s: 30 },
    }]);
  });

  it('puts the rule at the top of the list, ahead of the rules already there', () => {
    const existing = { ...BASE, rules: [rule('Golden hour', { type: 'sun', event: 'sunset', start_offset_min: -45, end_offset_min: 15 })] };
    expect(built('doorbell-popup', existing).rules.map((r) => r.name)).toEqual(['Front door doorbell', 'Golden hour']);
  });

  it('reuses a stream source that already shows the camera, and names the new one apart from existing ids', () => {
    const saved: Source = { ...FRONT_STREAM, id: 'porch', name: 'Porch' };
    const reused = built('doorbell-popup', { ...BASE, sources: [...BASE.sources, saved] });
    expect(reused.sources).toEqual([...BASE.sources, saved]);
    expect(reused.rules[0]?.source_id).toBe('porch');
    const taken = built('doorbell-popup', { ...BASE, sources: [...BASE.sources, { ...CAMERA, id: 'front-door', name: 'Elsewhere' }] });
    expect(taken.rules[0]?.source_id).toBe('front-door-2');
  });

  it('is repeatable: a second camera adds a second source and rule', () => {
    const once = built('doorbell-popup');
    const saved = { ...once, sources: once.sources.map((x, i) => ({ ...x, id: x.id ?? `s${i}` })), rules: once.rules.map((r) => ({ ...r, id: 'bell' })) };
    const second = { ...INPUTS, entities: { ...INPUTS.entities, camera: { entity_id: 'camera.garage', name: 'Garage' }, doorbell: { entity_id: 'binary_sensor.garage_ring', name: 'Garage ring' } } };
    const out = built('doorbell-popup', saved, second);
    expect(out.rules.map((r) => r.name)).toEqual(['Garage ring', 'Front door doorbell']);
    expect(out.sources.map((x) => x.name)).toEqual(['Camera', 'Front door', 'Garage']);
  });

  it('clips a long entity name to the name limit', () => {
    const long = { ...INPUTS, entities: { ...INPUTS.entities, doorbell: { ...FRONT_DOOR_BELL, name: 'x'.repeat(80) } } };
    expect(built('doorbell-popup', BASE, long).rules[0]?.name).toHaveLength(60);
  });

  it('needs Home Assistant to be connected', () => {
    for (const id of ['doorbell-popup', 'camera-person-popup']) {
      expect(blockedReason(BASE, recipe(id), ATV_CTX)).toBe('Home Assistant isn’t connected.');
      expect(blockedReason(BASE, recipe(id), HA_CTX)).toBeNull();
    }
  });

  it.each([
    ['doorbell-popup', { camera: null }, 'Pick a camera.'],
    ['doorbell-popup', { doorbell: null }, 'Pick a doorbell.'],
    ['doorbell-popup', { camera: FRONT_DOOR_BELL }, 'Pick a camera.'],
    ['camera-person-popup', { detection: null }, 'Pick a detection entity.'],
    ['camera-person-popup', { detection: { entity_id: 'binary_sensor.motion', name: 'Motion' } }, 'Pick a detection entity.'],
  ])('%s with a missing or wrong-domain entity is blocked', (id, patch, reason) => {
    const entities = { ...INPUTS.entities, ...patch };
    expect(recipe(id).build(BASE, { ...INPUTS, entities })).toEqual({ blocked: reason });
  });

  it('accepts a binary_sensor as the doorbell, with no event types', () => {
    const entities = { ...INPUTS.entities, doorbell: { entity_id: 'binary_sensor.front_door_ring', name: 'Front door ring' } };
    expect(built('doorbell-popup', BASE, { ...INPUTS, entities }).rules[0]?.trigger)
      .toEqual({ type: 'ha_event', entity_id: 'binary_sensor.front_door_ring', event_types: null, show_for_s: 30 });
  });

  it('uses the camera and detection entities picked, whatever else the inputs hold', () => {
    expect(INPUTS.entities.camera).toBe(FRONT_DOOR_CAMERA);
    expect(INPUTS.entities.detection).toBe(FRONT_DOOR_DETECTION);
  });
});

describe('card recipes', () => {
  const field = (label: string, entity_id: string) => ({ label, entity_id, attribute: null });
  const pick = (entity_id: string, name: string) => ({ entity_id, name });
  const bell = rule('Bell', { type: 'ha_event', entity_id: 'event.bell', event_types: null, show_for_s: 30 });
  const person = rule('Person', { type: 'ha_event', entity_id: 'event.person', event_types: ['person'], show_for_s: 30 });
  const golden = rule('Golden hour', { type: 'sun', event: 'sunset', start_offset_min: -45, end_offset_min: 15 });
  const withEntities = (base: GalleryInputs, entities: GalleryInputs['entities'], states: readonly string[] | null = null): GalleryInputs =>
    ({ ...base, entities, states });
  const deliveryMinimal = withEntities(DELIVERY_INPUTS, { status: DELIVERY_INPUTS.entities.status ?? null, eta: DELIVERY_INPUTS.entities.eta ?? null });

  it('Delivery adds a delivery card and a takeover rule that plays it while the order is on its way', () => {
    const out = built('delivery-card', BASE, DELIVERY_INPUTS);
    expect(out.sources[1]).toEqual({
      id: null, name: 'Food', kind: 'card',
      card: {
        title: 'Food',
        fields: [field('Status', 'sensor.food_order_status'), field('Arrives', 'sensor.food_eta'), field('From', 'sensor.food_restaurant'),
          field('PIN', 'sensor.food_dropoff_pin')],
        highlight_field: null, image_entity: null, map: { tracker_entity: 'device_tracker.food_courier' },
        layout: 'delivery',
        delivery: {
          roles: { status: 0, eta: 1, origin: 2, pin: 3 },
          status_phases: {
            in_the_works: 'preparing', confirmed: 'preparing', heading_to_store: 'preparing', picking_up_order: 'picking_up',
            out_for_delivery: 'on_the_way', arriving_soon: 'nearby', dropoff_arrived: 'at_door',
          },
        },
      },
    });
    expect(out.rules).toEqual([{
      ...NEW_RULE, name: 'Food', source_id: 'food',
      trigger: { type: 'ha_state', entity_id: 'sensor.food_order_status',
        match: { any_of: ['picking_up_order', 'out_for_delivery', 'arriving_soon', 'dropoff_arrived'] }, hold_after_min: 5, max_min: null,
        expires: { entity: 'sensor.food_eta', attribute: null, after_min: 5 } },
    }]);
  });

  it('Delivery ends the show 5 min after the same ETA the card shows', () => {
    const eta = (out: RulesSettings) => (out.rules[0]?.trigger as HaStateTrigger).expires;
    const card = (built('delivery-card', BASE, DELIVERY_INPUTS).sources[1] as { card: Card }).card;
    const arrives = card.fields[card.delivery?.roles.eta ?? -1];
    expect(eta(built('delivery-card', BASE, DELIVERY_INPUTS))).toEqual({ entity: arrives?.entity_id, attribute: arrives?.attribute, after_min: 5 });
  });

  it('Delivery leaves out the optional roles not picked', () => {
    const card = (built('delivery-card', BASE, deliveryMinimal).sources[1] as { card: Card }).card;
    expect(card.fields).toEqual([field('Status', 'sensor.food_order_status'), field('Arrives', 'sensor.food_eta')]);
    expect(card.delivery?.roles).toEqual({ status: 0, eta: 1, origin: null, pin: null });
    expect([card.image_entity, card.map]).toEqual([null, null]);
  });

  it('Delivery keeps only the phases and states the status entity can take', () => {
    const out = built('delivery-card', BASE, withEntities(deliveryMinimal, { ...deliveryMinimal.entities, status: FOOD_ORDER_WITH_OPTIONS }));
    expect((out.sources[1] as { card: Card }).card.delivery?.status_phases).toEqual(
      { in_the_works: 'preparing', picking_up_order: 'picking_up', out_for_delivery: 'on_the_way' });
    expect(out.rules[0]?.trigger).toMatchObject({ match: { any_of: ['picking_up_order', 'out_for_delivery'] } });
  });

  it('Delivery plays while the state is one the user chose, and needs at least one', () => {
    const out = built('delivery-card', BASE, withEntities(deliveryMinimal, deliveryMinimal.entities, ['out_for_delivery']));
    expect(out.rules[0]?.trigger).toMatchObject({ match: { any_of: ['out_for_delivery'] } });
    expect(recipe('delivery-card').build(BASE, withEntities(deliveryMinimal, deliveryMinimal.entities, []))).toEqual({ blocked: 'Pick at least one state.' });
    const noneLeft = withEntities(deliveryMinimal, { ...deliveryMinimal.entities, status: { ...FOOD_ORDER_WITH_OPTIONS, options: ['a', 'b'] } });
    expect(recipe('delivery-card').build(BASE, noneLeft)).toEqual({ blocked: 'Pick at least one state.' });
  });

  it('Delivery needs a status and an arrival time', () => {
    expect(recipe('delivery-card').build(BASE, withEntities(DELIVERY_INPUTS, { status: DELIVERY_INPUTS.entities.status ?? null })))
      .toEqual({ blocked: 'Pick an arrival time sensor.' });
  });

  it('Delivery goes after the camera pop-ups and ahead of every other rule', () => {
    const out = built('delivery-card', { ...BASE, rules: [bell, person, golden] }, deliveryMinimal);
    expect(out.rules.map((r) => r.name)).toEqual(['Bell', 'Person', 'Food', 'Golden hour']);
    expect(built('delivery-card', { ...BASE, rules: [bell] }, deliveryMinimal).rules.map((r) => r.name)).toEqual(['Bell', 'Food']);
  });

  it('names the card after the status entity, or the topic when its name has no status suffix', () => {
    const named = (name: string) => built('delivery-card', BASE, withEntities(deliveryMinimal,
      { ...deliveryMinimal.entities, status: pick('sensor.food_order_status', name) })).sources[1]?.name;
    expect(named('Burger Order Status')).toBe('Burger');
    expect(named('Takeout')).toBe('Delivery');
    expect(named('Order status')).toBe('Delivery');
  });

  it('Progress adds a progress card and a rotating rule appended after the rest', () => {
    const out = built('progress-card', { ...BASE, rules: [golden] }, PROGRESS_INPUTS);
    expect(out.sources[1]).toEqual({
      id: null, name: 'Printer', kind: 'card',
      card: {
        title: 'Printer',
        fields: [field('Ends', 'sensor.printer_end_time'), field('Started', 'sensor.printer_start_time'),
          field('Progress', 'sensor.printer_print_progress'), field('Printer task name', 'sensor.printer_task_name'),
          field('Printer current stage', 'sensor.printer_current_stage')],
        highlight_field: null, image_entity: 'camera.printer_camera', map: null, layout: 'progress',
        progress: { end: 0, start: 1, percent: 2, details: [3, 4] },
      },
    });
    expect(out.rules).toEqual([golden, {
      ...NEW_RULE, name: 'Printer', source_id: 'printer', mode: 'rotate',
      trigger: { type: 'ha_state', entity_id: 'sensor.printer_print_status',
        match: { any_of: ['prepare', 'running', 'pause', 'printing', 'run'] }, hold_after_min: 5, max_min: null },
    }]);
  });

  it('Progress leaves out the optional roles not picked and keeps details in slot order', () => {
    const { status, end } = PROGRESS_INPUTS.entities;
    const out = built('progress-card', BASE, withEntities(PROGRESS_INPUTS,
      { status: status ?? null, end: end ?? null, detail3: pick('sensor.printer_nozzle', 'Nozzle'), detail1: pick('sensor.printer_task_name', 'Task') }));
    const card = (out.sources[1] as { card: Card }).card;
    expect(card.fields).toEqual([field('Ends', 'sensor.printer_end_time'), field('Task', 'sensor.printer_task_name'), field('Nozzle', 'sensor.printer_nozzle')]);
    expect(card.progress).toEqual({ end: 0, start: null, percent: null, details: [1, 2] });
    expect(card.image_entity).toBeNull();
  });

  it('Progress keeps only the running states the status entity can take', () => {
    const status = { ...pick('sensor.printer_print_status', 'Printer print status'), options: ['idle', 'running', 'pause', 'finish'] };
    const out = built('progress-card', BASE, withEntities(PROGRESS_INPUTS, { ...PROGRESS_INPUTS.entities, status }));
    expect(out.rules[0]?.trigger).toMatchObject({ match: { any_of: ['running', 'pause'] } });
  });

  it('a long picked name is clipped to the label and title limits', () => {
    const long = 'x'.repeat(80);
    const out = built('progress-card', BASE, withEntities(PROGRESS_INPUTS,
      { ...PROGRESS_INPUTS.entities, status: pick('sensor.printer_print_status', `${long} print status`), detail1: pick('sensor.a', long) }));
    const card = (out.sources[1] as { card: Card }).card;
    expect(card.title).toHaveLength(60);
    expect(card.fields.find((f) => f.entity_id === 'sensor.a')?.label).toHaveLength(30);
  });
});

describe('added', () => {
  it('Rain and alerts are added once their entity has an activity', () => {
    expect(recipe('rain').added(BASE)).toBe(false);
    expect(recipe('rain').added({ ...BASE, activities: [activity('weather.rain', { type: 'rain', attribute: 'forecast' })] })).toBe(true);
    expect(recipe('alerts').added({ ...BASE, activities: [activity('weather.rain', { type: 'rain', attribute: 'forecast' })] })).toBe(false);
    expect(recipe('alerts').added({ ...BASE, activities: [activity('nws.alerts', { type: 'alert', min_severity: 'Severe' })] })).toBe(true);
  });

  it('Golden hour is added only for exactly the default sunset window', () => {
    const sun = (start_offset_min: number, end_offset_min: number, event: 'sunset' | 'sunrise' = 'sunset'): RulesSettings =>
      ({ ...BASE, rules: [rule('Golden hour', { type: 'sun', event, start_offset_min, end_offset_min })] });
    expect(recipe('golden-hour').added(sun(-45, 15))).toBe(true);
    expect(recipe('golden-hour').added(sun(-30, 15))).toBe(false);
    expect(recipe('golden-hour').added(sun(-45, 15, 'sunrise'))).toBe(false);
  });

  it('Now Playing is added for the selected player only', () => {
    const s: RulesSettings = {
      ...BASE, rules: [rule('Now Playing', { type: 'now_playing', device_id: 'living-room', apps: ['x'], hold_after_min: 5, max_min: null })],
    };
    expect(recipe('now-playing').added(s, { ...INPUTS, player: LIVING_ROOM })).toBe(true);
    expect(recipe('now-playing').added(s, { ...INPUTS, player: { device_id: 'bedroom' } })).toBe(false);
    expect(recipe('now-playing').added(s, { ...INPUTS, player: KITCHEN_SPEAKER })).toBe(false);
    expect(recipe('now-playing').added(s)).toBe(false);
  });

  it('Camera when rain is near is added once any 15 minute rain rule exists', () => {
    expect(recipe('rain-near').added(BASE)).toBe(false);
    expect(recipe('rain-near').added(built('rain-near'))).toBe(true);
    const other = { ...BASE, rules: [rule('Soon', { type: 'weather', condition: 'rain_within', within_min: 30, hold_after_min: 5, max_min: null })] };
    expect(recipe('rain-near').added(other)).toBe(false);
  });

  it.each(['team-games', 'weekday-mornings', 'team-live'])('%s can always be added again', (id) => {
    expect(recipe(id).added(built(id), INPUTS)).toBe(false);
    expect(recipe(id).repeatable).toBe(true);
  });
});

describe('blocked', () => {
  it('names the full list and what to do', () => {
    expect(blockedReason(withActivities(MAX_ACTIVITIES), recipe('team-games'), ATV_CTX)).toBe('Activities are full (10). Remove one to add this.');
    expect(blockedReason(withRules(MAX_RULES), recipe('golden-hour'), ATV_CTX)).toBe('Rules are full (20). Remove one to add this.');
    expect(blockedReason(withSources(MAX_SOURCES), recipe('now-playing'), ATV_CTX)).toBe('Sources are full (20). Remove one to add this.');
  });

  it('allows the last free slot', () => {
    expect(blockedReason(withActivities(MAX_ACTIVITIES - 1), recipe('team-games'), ATV_CTX)).toBeNull();
    expect(blockedReason(withRules(MAX_RULES - 1), recipe('golden-hour'), ATV_CTX)).toBeNull();
    expect(blockedReason(withSources(MAX_SOURCES - 1), recipe('now-playing'), ATV_CTX)).toBeNull();
  });

  it('Now Playing needs room for a rule as well as a source', () => {
    expect(blockedReason(withRules(MAX_RULES), recipe('now-playing'), ATV_CTX)).toBe('Rules are full (20). Remove one to add this.');
  });

  it('rule recipes need a source to play', () => {
    const none = { ...BASE, sources: [] };
    for (const id of ['rain-near', 'golden-hour', 'weekday-mornings', 'team-live']) {
      expect(blockedReason(none, recipe(id), ATV_CTX)).toBe('Add a source first: a rule needs something to play.');
    }
    expect(blockedReason(none, recipe('rain'), ATV_CTX)).toBeNull();
  });

  it('Now Playing needs an Apple TV or Home Assistant', () => {
    expect(blockedReason(BASE, recipe('now-playing'), { players: [], haConnected: false }))
      .toBe('Pair an Apple TV in Settings or connect Home Assistant to use this.');
    expect(blockedReason(BASE, recipe('now-playing'), { players: [], haConnected: true })).toBeNull();
    expect(blockedReason(BASE, recipe('now-playing'), ATV_CTX)).toBeNull();
  });

  it.each(['rain', 'alerts', 'golden-hour', 'rain-near'])('build refuses a second %s, as a conflict rebase would send it', (id) => {
    const once = built(id);
    const saved = { ...once, activities: once.activities?.map((a, i) => ({ ...a, id: `a${i}` })), rules: once.rules.map((r, i) => ({ ...r, id: `r${i}` })) };
    expect(recipe(id).build(saved, INPUTS)).toEqual({ blocked: `${recipe(id).title} is already added.` });
  });

  it('build refuses Now Playing for a player that already has a rule, but not for another', () => {
    const once = built('now-playing');
    const saved = { ...once, sources: once.sources.map((x, i) => ({ ...x, id: x.id ?? `s${i}` })), rules: once.rules.map((r) => ({ ...r, id: 'np' })) };
    expect(recipe('now-playing').build(saved, INPUTS)).toEqual({ blocked: 'Now Playing is already added.' });
    expect('settings' in recipe('now-playing').build(saved, { ...INPUTS, player: { device_id: 'bedroom' } })).toBe(true);
  });

  it('build refuses with the same reason when a list is full', () => {
    expect(recipe('team-games').build(withActivities(MAX_ACTIVITIES), INPUTS)).toEqual({ blocked: 'Activities are full (10). Remove one to add this.' });
  });

  it.each([
    ['team-games', { team: null }, 'Pick a team.'],
    ['team-live', { team: null }, 'Pick a team.'],
    ['now-playing', { player: null }, 'Pick a player.'],
    ['golden-hour', { source: null }, 'Pick a source.'],
    ['golden-hour', { source: 'gone' }, 'Pick a source.'],
    ['weekday-mornings', { start: '09:00', end: '09:00' }, 'Start and end must differ.'],
    ['weekday-mornings', { start: '', end: '09:00' }, 'Pick a start and end time.'],
  ])('%s with a missing or bad input is blocked', (id, patch, reason) => {
    expect(recipe(id as string).build(BASE, { ...INPUTS, ...(patch as Partial<GalleryInputs>) })).toEqual({ blocked: reason });
  });
});

describe('missingEntity', () => {
  const STATUS: EntityInput = { key: 'status', label: 'Status', noun: 'a status sensor', domains: ['sensor'], anchor: true };
  const PHOTO: EntityInput = { key: 'photo', label: 'Photo', noun: 'a photo', domains: ['image'], optional: true };
  const inputs = [STATUS, PHOTO];
  const status = { entity_id: 'sensor.food_order_status', name: 'Order status' };

  it('a required input needs a pick in one of its domains', () => {
    expect(missingEntity(inputs, {})?.key).toBe('status');
    expect(missingEntity(inputs, { status: null })?.key).toBe('status');
    expect(missingEntity(inputs, { status: { entity_id: 'camera.x', name: 'X' } })?.key).toBe('status');
  });

  it('an optional input may be empty, but a pick there must be in its domains', () => {
    expect(missingEntity(inputs, { status })).toBeUndefined();
    expect(missingEntity(inputs, { status, photo: null })).toBeUndefined();
    expect(missingEntity(inputs, { status, photo: { entity_id: 'image.food_courier_photo', name: 'Photo' } })).toBeUndefined();
    expect(missingEntity(inputs, { status, photo: { entity_id: 'sensor.x', name: 'X' } })?.key).toBe('photo');
  });
});

describe('helpers', () => {
  it('initialInputs defaults to the first player that has no Now Playing rule yet', () => {
    const withRule = { ...BASE, rules: [rule('Now Playing', { type: 'now_playing', device_id: 'living-room', apps: [], hold_after_min: 5, max_min: null })] };
    const players = [LIVING_ROOM, { device_id: 'bedroom' }];
    expect(initialInputs(BASE, players).player).toEqual(LIVING_ROOM);
    expect(initialInputs(withRule, players).player).toEqual({ device_id: 'bedroom' });
    expect(initialInputs(withRule, [LIVING_ROOM]).player).toEqual(LIVING_ROOM);
    expect(initialInputs(BASE, []).player).toBeNull();
  });

  it('initialInputs, when every player has its rule, defaults to the first player with no Now Playing pill yet', () => {
    const npRule = (device_id: string): Rule => rule(`NP ${device_id}`, { type: 'now_playing', device_id, apps: [], hold_after_min: 5, max_min: null });
    const players = [LIVING_ROOM, { device_id: 'bedroom' }];
    const s = { ...BASE, rules: [npRule('living-room'), npRule('bedroom')], activities: [activity('now_playing.atv_living_room', { type: 'now_playing' })] };
    expect(initialInputs(s, players).player).toEqual({ device_id: 'bedroom' });
    const both = { ...s, activities: [...(s.activities ?? []), activity('now_playing.atv_bedroom', { type: 'now_playing' })] };
    expect(initialInputs(both, players).player).toEqual(LIVING_ROOM);
  });

  it('predictNewId mirrors the server slug, numbering a collision', () => {
    expect(predictNewId('Now Playing', ['camera'])).toBe('now-playing');
    expect(predictNewId('Now Playing', ['now-playing'])).toBe('now-playing-2');
    expect(predictNewId('Now Playing', ['now-playing', 'now-playing-2'])).toBe('now-playing-3');
    expect(predictNewId('  Rock & Roll!! ', [])).toBe('rock-roll');
    expect(predictNewId('???', [], 'rule')).toBe('rule');
  });

  it('defaultSource prefers the first stream, then any source', () => {
    const card: Source = { id: 'nursery', name: 'Nursery', kind: 'card', card: { title: 'N', fields: [], highlight_field: null, image_entity: null, map: null } };
    expect(defaultSource({ ...BASE, sources: [card, CAMERA] })).toBe('camera');
    expect(defaultSource({ ...BASE, sources: [card] })).toBe('nursery');
    expect(defaultSource({ ...BASE, sources: [] })).toBeNull();
  });
});

describe('the agenda and next-up recipes', () => {
  const WITH_CALENDAR: RulesSettings = { ...BASE, calendars: ['calendar.family'] };
  const NO_CALENDAR = 'Add a calendar first: the agenda reads your calendars (Settings).';

  describe('Today’s agenda', () => {
    it('adds an agenda card and a rule that plays it inside the window while events remain', () => {
      const out = built('agenda-today', WITH_CALENDAR, { ...INPUTS, start: '06:30', end: '10:00' });
      expect(out.sources.slice(-1)[0]).toEqual({ id: null, name: 'Today’s agenda', kind: 'card', card: { title: 'Up Next', fields: [], highlight_field: null, image_entity: null, map: null, layout: 'agenda' } });
      expect(out.rules).toEqual([{
        id: null, name: 'Today’s agenda', enabled: true, source_id: 'today-s-agenda', mode: 'rotate',
        active_hours: { start: '06:30', end: '10:00' },
        trigger: { type: 'ha_state', entity_id: 'agenda.today', match: { above: 0 }, hold_after_min: 0, max_min: null },
      }]);
    });

    it('goes at the end of the rules: it rotates in, so it outranks nothing', () => {
      const popUp = rule('Bell', { type: 'ha_event', entity_id: 'event.bell', event_types: null, show_for_s: 30 });
      const sun = rule('Sun', { type: 'sun', event: 'sunset', start_offset_min: -45, end_offset_min: 15 });
      const out = built('agenda-today', { ...WITH_CALENDAR, rules: [popUp, sun] });
      expect(out.rules.map((r) => r.name)).toEqual(['Bell', 'Sun', 'Today’s agenda']);
    });

    it('is satisfied by a calendar that isn’t from Home Assistant', () => {
      const link = { id: 'family', kind: 'ics' as const, name: 'Family', host: 'example.com', url_set: true };
      expect(blockedReason({ ...BASE, calendar_sources: [link] }, recipe('agenda-today'), ATV_CTX)).toBeNull();
    });

    it('needs a calendar', () => {
      expect(blockedReason(BASE, recipe('agenda-today'), ATV_CTX)).toBe(NO_CALENDAR);
      expect(blockedReason({ ...BASE, calendars: [] }, recipe('agenda-today'), ATV_CTX)).toBe(NO_CALENDAR);
      expect(blockedReason(WITH_CALENDAR, recipe('agenda-today'), ATV_CTX)).toBeNull();
      expect(recipe('agenda-today').build(BASE, INPUTS)).toEqual({ blocked: NO_CALENDAR });
    });

    it('needs a start and an end that differ, like any window', () => {
      expect(recipe('agenda-today').build(WITH_CALENDAR, { ...INPUTS, start: '09:00', end: '09:00' })).toEqual({ blocked: 'Start and end must differ.' });
      expect(recipe('agenda-today').build(WITH_CALENDAR, { ...INPUTS, start: '', end: '09:00' })).toEqual({ blocked: 'Pick a start and end time.' });
    });

    it('is added once: a rule on the agenda is already there', () => {
      const once = built('agenda-today', WITH_CALENDAR);
      expect(recipe('agenda-today').added(once)).toBe(true);
      expect(recipe('agenda-today').added(WITH_CALENDAR)).toBe(false);
      expect(recipe('agenda-today').build(once, INPUTS)).toEqual({ blocked: 'Today’s agenda is already added.' });
    });

    it('needs room for a source and a rule', () => {
      expect(blockedReason({ ...withRules(MAX_RULES), calendars: ['calendar.family'] }, recipe('agenda-today'), ATV_CTX)).toBe('Rules are full (20). Remove one to add this.');
    });
  });

  describe('Next up', () => {
    it('adds the calendar activity with the picked lead', () => {
      const out = built('next-up', WITH_CALENDAR, { ...INPUTS, lead_min: 45 });
      expect(out.activities).toEqual([{
        id: null, name: 'Next up', enabled: true, entity: 'agenda.today', template: { type: 'calendar', lead_min: 45 }, active_when: null,
      }]);
    });

    it.each([4, 181, 7.5, Number.NaN])('refuses a lead of %s minutes', (lead_min) => {
      expect(recipe('next-up').build(WITH_CALENDAR, { ...INPUTS, lead_min })).toEqual({ blocked: 'Pick a lead time from 5 to 180 minutes.' });
    });

    it.each([5, 180])('takes a lead of %i minutes', (lead_min) => {
      expect(recipe('next-up').build(WITH_CALENDAR, { ...INPUTS, lead_min })).toHaveProperty('settings');
    });

    it('needs a calendar and room for an activity', () => {
      expect(blockedReason(BASE, recipe('next-up'), ATV_CTX)).toBe(NO_CALENDAR);
      expect(blockedReason({ ...withActivities(MAX_ACTIVITIES), calendars: ['calendar.family'] }, recipe('next-up'), ATV_CTX)).toBe('Activities are full (10). Remove one to add this.');
    });

    it('is added once', () => {
      const once = built('next-up', WITH_CALENDAR);
      expect(recipe('next-up').added(once)).toBe(true);
      expect(recipe('next-up').done(once, INPUTS, ATV_CTX)).toBe(true);
    });
  });
});

describe('the morning briefing recipes', () => {
  const EVERY_DAY = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];
  const HA_DOWN = { players: [], haConnected: false };
  const AGENDA_SOURCE: Source = { id: 'agenda', name: 'Agenda', kind: 'card', card: { title: 'Up Next', fields: [], highlight_field: null, image_entity: null, map: null, layout: 'agenda' } };
  const AGENDA_RULE: Rule = {
    id: 'agenda', name: 'Agenda', enabled: true, source_id: 'agenda', active_hours: { start: '07:00', end: '10:00' }, mode: 'rotate',
    trigger: { type: 'ha_state', entity_id: 'agenda.today', match: { above: 0 }, hold_after_min: 0, max_min: null },
  };
  const WITH_AGENDA: RulesSettings = { ...BASE, sources: [...BASE.sources, AGENDA_SOURCE], rules: [AGENDA_RULE] };
  const home = (...ids: string[]): GalleryInputs['entities'] =>
    Object.fromEntries(ids.map((entity_id, i) => ['home' + (i + 1), { entity_id, name: 'Item ' + (i + 1) }]));
  const inputs: GalleryInputs = { ...INPUTS, start: '07:00', end: '10:00', entities: {} };
  const briefingOf = (s: RulesSettings) => {
    const source = s.sources.find((x) => x.kind === 'card' && x.card.layout === 'briefing');
    return source?.kind === 'card' ? source.card.briefing : undefined;
  };

  it('adds a briefing card and a rule that rotates it in every day of the week', () => {
    const out = built('morning-briefing', BASE, inputs);
    expect(out.sources.slice(-1)[0]).toEqual({
      id: null, name: 'Morning briefing', kind: 'card',
      card: { title: 'Morning briefing', fields: [], highlight_field: null, image_entity: null, map: null, layout: 'briefing', briefing: { temperature_unit: 'fahrenheit', items: [] } },
    });
    expect(out.rules).toEqual([{
      id: null, name: 'Morning briefing', enabled: true, source_id: 'morning-briefing', mode: 'rotate', active_hours: null,
      trigger: { type: 'schedule', days: EVERY_DAY, start: '07:00', end: '10:00' },
    }]);
  });

  it('needs no calendar, Home Assistant or item', () => {
    expect(blockedReason(BASE, recipe('morning-briefing'), HA_DOWN)).toBeNull();
  });

  it('carries the unit and the picked items, each labeled with its name', () => {
    const out = built('morning-briefing', BASE, { ...inputs, unit: 'celsius', entities: home('sensor.packages', 'lock.back_door') });
    expect(briefingOf(out)).toEqual({ temperature_unit: 'celsius', items: [{ entity_id: 'sensor.packages', label: 'Item 1' }, { entity_id: 'lock.back_door', label: 'Item 2' }] });
  });

  it('refuses the same item twice', () => {
    expect(recipe('morning-briefing').build(BASE, { ...inputs, entities: home('sensor.a', 'sensor.a') }))
      .toEqual({ blocked: 'Each item needs a different entity.' });
  });

  it('refuses a time window that is empty', () => {
    expect(recipe('morning-briefing').build(BASE, { ...inputs, end: '07:00' })).toEqual({ blocked: 'Start and end must differ.' });
  });

  it('is added once there is a briefing card', () => {
    const once = built('morning-briefing', BASE, inputs);
    expect(recipe('morning-briefing').added(BASE)).toBe(false);
    expect(recipe('morning-briefing').added(once)).toBe(true);
  });

  it('turning off the agenda rule disables it and keeps the card and rule', () => {
    const out = built('agenda-rule-off', WITH_AGENDA, inputs);
    expect(out.sources).toEqual(WITH_AGENDA.sources);
    expect(out.rules).toEqual([{ ...AGENDA_RULE, enabled: false }]);
  });

  it('leaves rules that don\u2019t play an agenda card alone', () => {
    const other = rule('Camera', { type: 'schedule', days: ['mon'], start: '07:00', end: '08:00' });
    expect(built('agenda-rule-off', { ...WITH_AGENDA, rules: [other, AGENDA_RULE] }, inputs).rules[0]).toEqual(other);
  });

  it('has nothing to turn off without an enabled agenda rule, or once a briefing card exists', () => {
    const done = (s: RulesSettings) => recipe('agenda-rule-off').done(s, inputs, HA_DOWN);
    expect(done(WITH_AGENDA)).toBe(false);
    expect(done(BASE)).toBe(true);
    expect(done({ ...WITH_AGENDA, rules: [{ ...AGENDA_RULE, enabled: false }] })).toBe(true);
    expect(done(built('morning-briefing', WITH_AGENDA, inputs))).toBe(true);
  });

  it('still applies after the briefing card was added, or the rule was turned off elsewhere', () => {
    const added = built('morning-briefing', WITH_AGENDA, inputs);
    expect(built('agenda-rule-off', added, inputs).rules.find((r) => r.id === 'agenda')?.enabled).toBe(false);
    expect(built('agenda-rule-off', BASE, inputs)).toEqual(BASE);
  });
});
