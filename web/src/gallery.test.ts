import { describe, expect, it } from 'vitest';
import type { Activity, Rule, RulesSettings, Source } from './api';
import { MAX_ACTIVITIES } from './activitiesForm';
import { RECIPES, blockedReason, defaultSource, initialInputs, predictNewId, recipeById, type GalleryInputs, type Recipe } from './gallery';
import { BASE, CAMERA, INPUTS, KITCHEN_SPEAKER, LIVING_ROOM, NOW_PLAYING_SOURCE, deepFreeze } from './galleryBase';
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

describe('helpers', () => {
  it('initialInputs defaults to the first player that has no Now Playing rule yet', () => {
    const withRule = { ...BASE, rules: [rule('Now Playing', { type: 'now_playing', device_id: 'living-room', apps: [], hold_after_min: 5, max_min: null })] };
    const players = [LIVING_ROOM, { device_id: 'bedroom' }];
    expect(initialInputs(BASE, players).player).toEqual(LIVING_ROOM);
    expect(initialInputs(withRule, players).player).toEqual({ device_id: 'bedroom' });
    expect(initialInputs(withRule, [LIVING_ROOM]).player).toEqual(LIVING_ROOM);
    expect(initialInputs(BASE, []).player).toBeNull();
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
