import { describe, expect, it } from 'vitest';
import type { AtvApp, HaEventTrigger, HaStateTrigger, NowPlayingTrigger, Rule, ScheduleTrigger, SportsTrigger, SunTrigger, Trigger, WeatherTrigger } from './api';
import {
  DEFAULT_HOLD_MIN,
  MAX_ANY_OF,
  MAX_RULES,
  addAnyOfValues,
  focusAfterRemove,
  MAX_TRIGGER_APPS,
  appChips,
  appOptions,
  appsHint,
  appsOffText,
  emptyRule,
  isRotate,
  matchKind,
  ruleErrorsFromServer,
  setHaEventEntity,
  toggleEventType,
  setWeatherCondition,
  setAnyOf,
  setMatch,
  switchMatch,
  setRotate,
  switchTrigger,
  toRulePayload,
  toggleApp,
  validateRule,
  validateRuleList,
} from './ruleForm';

const SOURCES = ['camera', 'sky'];
const SUN: SunTrigger = { type: 'sun', event: 'sunset', start_offset_min: -45, end_offset_min: 15 };
const SCHEDULE: ScheduleTrigger = { type: 'schedule', days: ['mon', 'fri'], start: '18:00', end: '19:00' };
const HA: HaStateTrigger = {
  type: 'ha_state', entity_id: 'binary_sensor.door', match: { equals: 'on' }, hold_after_min: 5, max_min: null,
};
const RULE: Rule = {
  id: 'golden-hour', name: 'Golden hour', enabled: true, source_id: 'camera', trigger: SUN, active_hours: null,
};
const withTrigger = (trigger: Trigger, over: Partial<Rule> = {}): Rule => ({ ...RULE, trigger, ...over });
const errors = (rule: Rule) => validateRule(rule, SOURCES);

describe('defaults', () => {
  it('starts a new rule enabled, on the given source, with a valid sunset trigger', () => {
    const draft = emptyRule('sky');
    expect(draft).toMatchObject({ id: null, enabled: true, source_id: 'sky', active_hours: null });
    expect(draft.trigger.type).toBe('sun');
    expect(Object.keys(validateRule({ ...draft, name: 'x' }, SOURCES))).toEqual([]);
  });

  it('defaults an HA trigger’s hold to 5 minutes with no cap', () => {
    const rule = switchTrigger(RULE, 'ha_state');
    expect(rule.trigger).toMatchObject({ type: 'ha_state', hold_after_min: DEFAULT_HOLD_MIN, max_min: null, expires: null });
    expect(DEFAULT_HOLD_MIN).toBe(5);
  });
});

describe('switchTrigger', () => {
  it('keeps the name, source, enabled flag and active hours', () => {
    const rule: Rule = { ...RULE, enabled: false, source_id: 'sky', active_hours: { start: '08:00', end: '22:00' } };
    for (const type of ['schedule', 'ha_state', 'sun'] as const) {
      const out = switchTrigger(rule, type);
      expect(out.trigger.type).toBe(type);
      expect(out).toMatchObject({ id: rule.id, name: rule.name, enabled: false, source_id: 'sky', active_hours: rule.active_hours });
    }
  });

  it('leaves the trigger alone when the type doesn’t change', () => {
    expect(switchTrigger(RULE, 'sun')).toBe(RULE);
  });
});

describe('validateRule mirrors the server’s 422 boundaries', () => {
  it('name: 1–60 characters after trimming', () => {
    expect(errors({ ...RULE, name: ' ' })).toHaveProperty('name');
    expect(errors({ ...RULE, name: 'a'.repeat(61) })).toHaveProperty('name');
    expect(errors({ ...RULE, name: 'a'.repeat(60) })).toEqual({});
  });

  it('source: must be one of the saved sources', () => {
    expect(errors({ ...RULE, source_id: 'gone' })).toHaveProperty('source_id');
  });

  it('sun offsets: whole minutes within ±240', () => {
    expect(errors(withTrigger({ ...SUN, start_offset_min: -240, end_offset_min: 240 }))).toEqual({});
    expect(errors(withTrigger({ ...SUN, start_offset_min: -241 }))).toHaveProperty('trigger.start_offset_min');
    expect(errors(withTrigger({ ...SUN, end_offset_min: 241 }))).toHaveProperty('trigger.end_offset_min');
    expect(errors(withTrigger({ ...SUN, end_offset_min: 1.5 }))).toHaveProperty('trigger.end_offset_min');
  });

  it('sun: sunrise and sunset need start before end; golden hour does not', () => {
    expect(errors(withTrigger({ ...SUN, start_offset_min: 10, end_offset_min: 10 }))).toHaveProperty('trigger');
    expect(errors(withTrigger({ ...SUN, event: 'sunrise', start_offset_min: 5, end_offset_min: 0 }))).toHaveProperty('trigger');
    expect(errors(withTrigger({ ...SUN, event: 'golden_hour_evening', start_offset_min: 10, end_offset_min: 0 }))).toEqual({});
  });

  it('schedule: at least one day, no repeats', () => {
    expect(errors(withTrigger(SCHEDULE))).toEqual({});
    expect(errors(withTrigger({ ...SCHEDULE, days: [] }))).toHaveProperty('trigger.days');
    expect(errors(withTrigger({ ...SCHEDULE, days: ['mon', 'mon'] }))).toHaveProperty('trigger.days');
  });

  it('schedule: 24-hour HH:MM times that differ (an overnight span is fine)', () => {
    expect(errors(withTrigger({ ...SCHEDULE, start: '23:59', end: '00:00' }))).toEqual({});
    expect(errors(withTrigger({ ...SCHEDULE, start: '24:00' }))).toHaveProperty('trigger.start');
    expect(errors(withTrigger({ ...SCHEDULE, end: '9:00' }))).toHaveProperty('trigger.end');
    expect(errors(withTrigger({ ...SCHEDULE, start: '18:00', end: '18:00' }))).toHaveProperty('trigger');
  });

  it('ha_state: a domain.object entity id', () => {
    expect(errors(withTrigger(HA))).toEqual({});
    expect(errors(withTrigger({ ...HA, entity_id: '' }))).toHaveProperty('trigger.entity_id');
    expect(errors(withTrigger({ ...HA, entity_id: 'Sensor.Door' }))).toHaveProperty('trigger.entity_id');
    expect(errors(withTrigger({ ...HA, entity_id: 'door' }))).toHaveProperty('trigger.entity_id');
  });

  it('ha_state: equals is a non-empty state, above/below a finite number', () => {
    expect(errors(withTrigger({ ...HA, match: { equals: '' } }))).toHaveProperty('trigger.match');
    expect(errors(withTrigger({ ...HA, match: { equals: 'x'.repeat(256) } }))).toHaveProperty('trigger.match');
    expect(errors(withTrigger({ ...HA, match: { above: -3.5 } }))).toEqual({});
    expect(errors(withTrigger({ ...HA, match: { below: Number.NaN } }))).toHaveProperty('trigger.match');
  });

  it('ha_state: hold 0–120 and cap 1–720 or none', () => {
    expect(errors(withTrigger({ ...HA, hold_after_min: 0, max_min: 1 }))).toEqual({});
    expect(errors(withTrigger({ ...HA, hold_after_min: 120, max_min: 720 }))).toEqual({});
    expect(errors(withTrigger({ ...HA, hold_after_min: 121 }))).toHaveProperty('trigger.hold_after_min');
    expect(errors(withTrigger({ ...HA, hold_after_min: -1 }))).toHaveProperty('trigger.hold_after_min');
    expect(errors(withTrigger({ ...HA, max_min: 0 }))).toHaveProperty('trigger.max_min');
    expect(errors(withTrigger({ ...HA, max_min: 721 }))).toHaveProperty('trigger.max_min');
  });

  it('ha_state: an optional expiry needs an entity and whole minutes 0–1440', () => {
    const expires = { entity: 'sensor.order_eta', attribute: 'eta', after_min: 5 };
    expect(errors(withTrigger({ ...HA, expires }))).toEqual({});
    expect(errors(withTrigger({ ...HA, expires: null }))).toEqual({});
    expect(errors(withTrigger({ ...HA, expires: { ...expires, attribute: null, after_min: 0 } }))).toEqual({});
    expect(errors(withTrigger({ ...HA, expires: { ...expires, after_min: 1440 } }))).toEqual({});
    expect(errors(withTrigger({ ...HA, expires: { ...expires, entity: '' } }))).toHaveProperty('trigger.expires.entity');
    expect(errors(withTrigger({ ...HA, expires: { ...expires, entity: 'eta' } }))).toHaveProperty('trigger.expires.entity');
    for (const after_min of [-1, 1441, 5.5, Number.NaN]) {
      expect(errors(withTrigger({ ...HA, expires: { ...expires, after_min } }))).toHaveProperty('trigger.expires.after_min');
    }
  });

  it('ha_state: the saved expiry is trimmed and a blank attribute becomes none', () => {
    const draft = withTrigger({ ...HA, expires: { entity: ' sensor.order_eta ', attribute: '  ', after_min: 5 } });
    expect((toRulePayload(draft).trigger as HaStateTrigger).expires).toEqual({ entity: 'sensor.order_eta', attribute: null, after_min: 5 });
  });

  it('active hours: valid, differing times', () => {
    expect(errors({ ...RULE, active_hours: { start: '22:00', end: '06:00' } })).toEqual({});
    expect(errors({ ...RULE, active_hours: { start: '25:00', end: '06:00' } })).toHaveProperty('active_hours.start');
    expect(errors({ ...RULE, active_hours: { start: '06:00', end: '06:00' } })).toHaveProperty('active_hours');
  });
});

describe('match editing', () => {
  it('reads and sets the one comparison', () => {
    expect(matchKind({ equals: 'on' })).toBe('equals');
    expect(matchKind({ below: 3 })).toBe('below');
    expect(setMatch('above', '42.5')).toEqual({ above: 42.5 });
    expect(setMatch('equals', 'on')).toEqual({ equals: 'on' });
    expect(Number.isNaN((setMatch('below', 'abc') as { below: number }).below)).toBe(true);
    expect(Number.isNaN((setMatch('below', '  ') as { below: number }).below)).toBe(true);
  });
});

describe('any_of matches', () => {
  const anyOf = (values: readonly string[]) => errors(withTrigger({ ...HA, match: { any_of: values } }));

  it('takes 1–16 distinct values of 1–64 characters', () => {
    expect(anyOf(['a'])).toEqual({});
    expect(anyOf(Array.from({ length: MAX_ANY_OF }, (_, i) => `${i}`.padEnd(64, 'x')))).toEqual({});
    expect(anyOf([])).toHaveProperty('trigger.match');
    expect(anyOf(Array.from({ length: MAX_ANY_OF + 1 }, (_, i) => `s${i}`))).toHaveProperty('trigger.match');
    expect(anyOf(['  '])).toHaveProperty('trigger.match');
    expect(anyOf(['x'.repeat(65)])).toHaveProperty('trigger.match');
    expect(anyOf(['a', 'a'])).toHaveProperty('trigger.match');
  });

  it('is its own kind and is set from a list', () => {
    expect(matchKind({ any_of: ['a'] })).toBe('any_of');
    expect(setAnyOf(['a', 'b'])).toEqual({ any_of: ['a', 'b'] });
  });

  it('switching kinds seeds the list from the old value and takes the first value back', () => {
    expect(switchMatch({ equals: 'out_for_delivery' }, 'any_of')).toEqual({ any_of: ['out_for_delivery'] });
    expect(switchMatch({ equals: '' }, 'any_of')).toEqual({ any_of: [] });
    expect(switchMatch({ above: 3 }, 'any_of')).toEqual({ any_of: ['3'] });
    expect(switchMatch({ any_of: ['a', 'b'] }, 'equals')).toEqual({ equals: 'a' });
    expect(switchMatch({ any_of: [] }, 'equals')).toEqual({ equals: '' });
    expect(Number.isNaN((switchMatch({ any_of: ['a'] }, 'above') as { above: number }).above)).toBe(true);
    const same = { any_of: ['a'] };
    expect(switchMatch(same, 'any_of')).toBe(same);
  });

  it('adds trimmed, comma-separated values once each, up to the cap', () => {
    expect(addAnyOfValues(['a'], ' b, c ,,a ')).toEqual(['a', 'b', 'c']);
    expect(addAnyOfValues([], '   ')).toEqual([]);
    const full = Array.from({ length: MAX_ANY_OF }, (_, i) => `s${i}`);
    expect(addAnyOfValues(full, 'extra')).toEqual(full);
  });

  it('after a chip is removed, focus goes to the next chip, else the previous one, else the input', () => {
    expect(focusAfterRemove(3, 0)).toBe(0);
    expect(focusAfterRemove(3, 1)).toBe(1);
    expect(focusAfterRemove(3, 2)).toBe(1);
    expect(focusAfterRemove(1, 0)).toBeNull();
  });

  it('a saved any_of rule loads, edits and goes back out as a list', () => {
    const loaded: Rule = { ...RULE, trigger: { ...HA, match: { any_of: ['picking_up_order', 'out_for_delivery'] } } };
    expect(matchKind((loaded.trigger as HaStateTrigger).match)).toBe('any_of');
    const values = (loaded.trigger as HaStateTrigger & { match: { any_of: readonly string[] } }).match.any_of;
    const edited: Rule = { ...loaded, trigger: { ...HA, match: setAnyOf([...values.slice(1), 'arriving_soon']) } };
    expect(validateRule(edited, SOURCES)).toEqual({});
    expect((toRulePayload(edited).trigger as HaStateTrigger).match).toEqual({ any_of: ['out_for_delivery', 'arriving_soon'] });
  });
});

describe('list and server errors', () => {
  it('caps the list at the server’s limit', () => {
    expect(validateRuleList(Array.from({ length: MAX_RULES }, () => RULE))).toEqual({});
    expect(validateRuleList(Array.from({ length: MAX_RULES + 1 }, () => RULE))).toHaveProperty('rules');
  });

  it('keeps only this rule’s fields, relative to it', () => {
    const fields = { 'rules.2.trigger.days': 'bad', 'rules.2.trigger': 'empty', 'rules.20.name': 'x', 'sources.2.url': 'y' };
    expect(ruleErrorsFromServer(fields, 2)).toEqual({ 'trigger.days': 'bad', trigger: 'empty' });
  });

  it('trims the name and entity id in the payload without mutating the draft', () => {
    const draft = withTrigger({ ...HA, entity_id: ' binary_sensor.door ' }, { name: ' Door ' });
    const out = toRulePayload(draft);
    expect(out.name).toBe('Door');
    expect((out.trigger as HaStateTrigger).entity_id).toBe('binary_sensor.door');
    expect(draft.name).toBe(' Door ');
  });
});

const NP: NowPlayingTrigger = {
  type: 'now_playing', device_id: 'living-room', apps: [], hold_after_min: 5, max_min: null,
};
const app = (bundle_id: string, name = bundle_id): AtvApp => ({ bundle_id, name });
const ids = (n: number) => Array.from({ length: n }, (_, i) => `com.example.app${i}`);

describe('the Now Playing trigger', () => {
  it('defaults to any app, a 5 minute hold and no cap, with no Apple TV picked', () => {
    expect(switchTrigger(RULE, 'now_playing').trigger).toEqual({ ...NP, device_id: '' });
    expect(errors(switchTrigger(RULE, 'now_playing'))).toEqual({ 'trigger.device_id': 'Pick an Apple TV.' });
    expect(errors(withTrigger(NP))).toEqual({});
  });

  it('mirrors the server: up to 50 distinct bundle ids, hold 0–120, cap 1–720 or none', () => {
    expect(MAX_TRIGGER_APPS).toBe(50);
    expect(errors(withTrigger({ ...NP, apps: ids(50) }))).toEqual({});
    expect(errors(withTrigger({ ...NP, apps: ids(51) }))).toHaveProperty('trigger.apps');
    expect(errors(withTrigger({ ...NP, apps: ['com.a', 'com.a'] }))).toHaveProperty('trigger.apps');
    expect(errors(withTrigger({ ...NP, apps: ['-bad'] }))).toHaveProperty('trigger.apps');
    expect(errors(withTrigger({ ...NP, hold_after_min: 121, max_min: 0 }))).toEqual({
      'trigger.hold_after_min': expect.any(String), 'trigger.max_min': expect.any(String),
    });
  });

  it('toggles an app on and off without mutating, and stops adding at the cap', () => {
    const one = toggleApp(NP, 'com.apple.TVWatchList');
    expect(one.apps).toEqual(['com.apple.TVWatchList']);
    expect(NP.apps).toEqual([]);
    expect(toggleApp(one, 'com.apple.TVWatchList').apps).toEqual([]);
    const full = { ...NP, apps: ids(50) };
    expect(toggleApp(full, 'com.example.more')).toBe(full);
    expect(toggleApp(full, 'com.example.app3').apps).toHaveLength(49);
  });

  it('keeps a chosen app that is no longer installed, named from what played when it can be', () => {
    const chips = appChips(['com.a', 'com.gone', 'com.seen'], [app('com.a', 'Apple TV+')], [app('com.seen', 'Example+')]);
    expect(chips).toEqual([
      { bundle_id: 'com.a', name: 'Apple TV+', missing: false, unseen: true },
      { bundle_id: 'com.gone', name: 'com.gone', missing: true, unseen: true },
      { bundle_id: 'com.seen', name: 'Example+', missing: false, unseen: false },
    ]);
  });

  it('marks nothing missing while the installed list is unknown', () => {
    expect(appChips(['com.a'], null, [])).toEqual([{ bundle_id: 'com.a', name: 'com.a', missing: false, unseen: true }]);
  });

  it('lists recently playing apps first, then the rest, filtered by name or bundle id', () => {
    const installed = [app('com.disney', 'Disney+'), app('com.plex', 'Plex'), app('com.example-prime', 'Example')];
    const recent = [app('com.example', 'Example+'), app('com.plex', 'Plex')];
    expect(appOptions(installed, recent, '')).toEqual({ recent, installed: [installed[0], installed[2]] });
    expect(appOptions(installed, recent, 'EXAM')).toEqual({ recent: [recent[0]], installed: [installed[2]] });
    expect(appOptions(installed, recent, 'com.dis')).toEqual({ recent: [], installed: [installed[0]] });
    expect(appOptions(null, recent, ' plex ')).toEqual({ recent: [recent[1]], installed: [] });
  });
});

describe('the apps row without the app list', () => {
  it('counts chosen apps whether or not the app list is paired, since they filter either way', () => {
    expect(appsHint(true, 2)).toEqual({ count: 2, text: 'chosen' });
    expect(appsHint(false, 2)).toEqual({ count: 2, text: 'chosen' });
    expect(appsHint(true, 0)).toEqual({ count: null, text: 'None chosen: any app counts' });
    expect(appsHint(false, 0)).toEqual({ count: null, text: 'Any app counts' });
  });

  it('says chosen apps already filter, and that pairing is for adding more', () => {
    expect(appsOffText(0)).toBe('Pair the app list to filter by app.');
    expect(appsOffText(2)).toBe('Only the chosen apps start this rule. Pair the app list to add others.');
  });
});

describe('a Now Playing trigger on an HA media player', () => {
  const HA_NP: NowPlayingTrigger = { type: 'now_playing', entity_id: 'media_player.kitchen_speaker', apps: ['Apple Music'], hold_after_min: 5, max_min: null };

  it('takes app names, and needs a media player', () => {
    expect(errors(withTrigger(HA_NP))).toEqual({});
    expect(errors(withTrigger({ ...HA_NP, entity_id: '' }))).toEqual({ 'trigger.entity_id': 'Pick a media player.' });
    expect(errors(withTrigger({ ...HA_NP, entity_id: 'light.x' }))).toHaveProperty('trigger.entity_id');
    expect(errors(withTrigger({ ...HA_NP, apps: ['a\nb'] }))).toHaveProperty('trigger.apps');
  });

  it('an Apple TV trigger still refuses an app name', () => {
    expect(errors(withTrigger({ ...NP, apps: ['Apple Music'] }))).toHaveProperty('trigger.apps');
  });
});

describe('rule mode', () => {
  const base = emptyRule('camera');

  it('a new rule takes over, and its payload has no mode key', () => {
    expect(isRotate(base)).toBe(false);
    expect('mode' in toRulePayload({ ...base, name: 'A' })).toBe(false);
  });

  it('the switch maps to mode: rotate and back to no key at all', () => {
    const on = setRotate(base, true);
    expect(on.mode).toBe('rotate');
    expect(toRulePayload({ ...on, name: 'A' }).mode).toBe('rotate');
    expect('mode' in setRotate(on, false)).toBe(false);
    expect(setRotate(setRotate(base, true), false)).toEqual(base);
  });

  it('loading a rotate rule turns the switch on; an explicit takeover reads as off', () => {
    expect(isRotate({ ...base, mode: 'rotate' })).toBe(true);
    expect(isRotate({ ...base, mode: 'takeover' })).toBe(false);
  });
});


describe('weather trigger', () => {
  const ALERT: WeatherTrigger = { type: 'weather', condition: 'alert', min_severity: 'severe', hold_after_min: 5, max_min: null };

  it('switches in with the server’s defaults: alert, Severe, 5 min hold, no cap', () => {
    const rule = switchTrigger(RULE, 'weather');
    expect(rule.trigger).toEqual(ALERT);
    expect(errors({ ...rule, name: 'x' })).toEqual({});
  });

  it('changing the condition drops the fields it doesn’t use, adds its defaults and keeps hold and cap', () => {
    const held: WeatherTrigger = { ...ALERT, min_severity: 'extreme', hold_after_min: 10, max_min: 90 };
    const within = setWeatherCondition(held, 'rain_within');
    expect(within).toEqual({ type: 'weather', condition: 'rain_within', within_min: 30, hold_after_min: 10, max_min: 90 });
    expect(setWeatherCondition(within, 'raining')).toEqual({ type: 'weather', condition: 'raining', hold_after_min: 10, max_min: 90 });
    expect(setWeatherCondition(within, 'alert')).toEqual({ ...ALERT, hold_after_min: 10, max_min: 90 });
  });

  it('choosing the condition already set leaves the trigger as it is', () => {
    const edited: WeatherTrigger = { ...ALERT, min_severity: 'moderate' };
    expect(setWeatherCondition(edited, 'alert')).toBe(edited);
    const within = setWeatherCondition(ALERT, 'rain_within');
    expect(setWeatherCondition({ ...within, within_min: 45 } as WeatherTrigger, 'rain_within')).toMatchObject({ within_min: 45 });
  });

  it('within_min: whole minutes 5 to 60, like the server', () => {
    const within = (n: number) => withTrigger({ type: 'weather', condition: 'rain_within', within_min: n, hold_after_min: 5, max_min: null });
    expect(errors(within(5))).toEqual({});
    expect(errors(within(60))).toEqual({});
    for (const bad of [4, 61, 30.5, Number.NaN]) expect(errors(within(bad))).toHaveProperty('trigger.within_min');
  });

  it('hold and cap use the same bounds as a sensor rule', () => {
    expect(errors(withTrigger({ ...ALERT, hold_after_min: 121 }))).toHaveProperty('trigger.hold_after_min');
    expect(errors(withTrigger({ ...ALERT, hold_after_min: -1 }))).toHaveProperty('trigger.hold_after_min');
    expect(errors(withTrigger({ ...ALERT, max_min: 0 }))).toHaveProperty('trigger.max_min');
    expect(errors(withTrigger({ ...ALERT, max_min: 720 }))).toEqual({});
    expect(errors(withTrigger({ ...ALERT, max_min: 721 }))).toHaveProperty('trigger.max_min');
  });

  it('a payload carries only the fields of its condition, so it round-trips with the server', () => {
    const payload = toRulePayload(withTrigger(setWeatherCondition(ALERT, 'raining')));
    expect(Object.keys(payload.trigger).sort()).toEqual(['condition', 'hold_after_min', 'max_min', 'type']);
  });
});

describe('sports trigger', () => {
  const GAME: SportsTrigger = { type: 'sports', team: 'sports.nba_18' };

  it('switches in with no team picked yet, and asks for one', () => {
    const rule = switchTrigger(RULE, 'sports');
    expect(rule.trigger).toEqual({ type: 'sports', team: '' });
    expect(errors({ ...rule, name: 'x' })).toEqual({ 'trigger.team': 'Pick a team' });
  });

  it('a league with no team yet, or a bad id, is not a team', () => {
    for (const team of ['sports.nba_', 'sports.xfl_1', 'sensor.nba_18', 'sports.nba_0', 'sports.nba_abc']) {
      expect(errors(withTrigger({ type: 'sports', team }))).toHaveProperty('trigger.team');
    }
  });

  it('a valid team passes and the payload is exactly the trigger', () => {
    expect(errors(withTrigger(GAME))).toEqual({});
    expect(toRulePayload(withTrigger(GAME)).trigger).toEqual(GAME);
  });

  it('maps the server’s trigger.team error onto its rule', () => {
    const fields = { 'rules.0.trigger.team': 'a built-in team is sports.<…>', 'rules.1.name': 'x' };
    expect(ruleErrorsFromServer(fields, 0)).toEqual({ 'trigger.team': 'a built-in team is sports.<…>' });
  });
});


describe('ha_event', () => {
  const BELL: HaEventTrigger = { type: 'ha_event', entity_id: 'event.doorbell', event_types: ['ring'], show_for_s: 30 };

  it('starts with every event type and 30 seconds', () => {
    expect(switchTrigger(RULE, 'ha_event').trigger).toEqual({ type: 'ha_event', entity_id: '', event_types: null, show_for_s: 30 });
  });

  it('accepts an event or binary_sensor entity and nothing else', () => {
    expect(errors(withTrigger(BELL))).toEqual({});
    expect(errors(withTrigger({ ...BELL, entity_id: 'binary_sensor.ring', event_types: null }))).toEqual({});
    expect(errors(withTrigger({ ...BELL, entity_id: '' }))).toHaveProperty('trigger.entity_id');
    expect(errors(withTrigger({ ...BELL, entity_id: 'sensor.door' }))).toHaveProperty('trigger.entity_id');
  });

  it('keeps show-for within 10 to 600 whole seconds', () => {
    for (const ok of [10, 600]) expect(errors(withTrigger({ ...BELL, show_for_s: ok }))).toEqual({});
    for (const bad of [9, 601, 30.5, Number.NaN]) {
      expect(errors(withTrigger({ ...BELL, show_for_s: bad }))).toHaveProperty('trigger.show_for_s');
    }
  });

  it('allows up to 16 non-empty event types of at most 40 characters, and none on a binary_sensor', () => {
    expect(errors(withTrigger({ ...BELL, event_types: [] }))).toHaveProperty('trigger.event_types');
    expect(errors(withTrigger({ ...BELL, event_types: Array.from({ length: 17 }, (_, i) => `t${i}`) }))).toHaveProperty('trigger.event_types');
    expect(errors(withTrigger({ ...BELL, event_types: ['x'.repeat(41)] }))).toHaveProperty('trigger.event_types');
    expect(errors(withTrigger({ ...BELL, event_types: [''] }))).toHaveProperty('trigger.event_types');
    expect(errors(withTrigger({ ...BELL, entity_id: 'binary_sensor.ring' }))).toHaveProperty('trigger.event_types');
  });

  it('clears the event types when the entity changes to a binary_sensor, and keeps them for another event entity', () => {
    expect(setHaEventEntity(BELL, 'binary_sensor.ring').event_types).toBeNull();
    expect(setHaEventEntity(BELL, 'event.garage').event_types).toEqual(['ring']);
  });

  it('toggles an event type on and off; none left means every type, and the list stops at 16', () => {
    const any: HaEventTrigger = { ...BELL, event_types: null };
    expect(toggleEventType(any, 'person').event_types).toEqual(['person']);
    expect(toggleEventType({ ...BELL, event_types: ['ring', 'person'] }, 'ring').event_types).toEqual(['person']);
    expect(toggleEventType(BELL, 'ring').event_types).toBeNull();
    const full = { ...BELL, event_types: Array.from({ length: 16 }, (_, i) => `t${i}`) };
    expect(toggleEventType(full, 'extra')).toBe(full);
  });

  it('trims the entity id in the payload', () => {
    expect(toRulePayload(withTrigger({ ...BELL, entity_id: ' event.doorbell ' })).trigger).toEqual(BELL);
  });
});
