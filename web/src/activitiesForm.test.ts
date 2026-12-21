import { describe, expect, it } from 'vitest';
import type { Activity } from './api';
import {
  DEFAULT_COMPACT_ROTATE_S,
  MAX_ACTIVITIES,
  MAX_COMPACT_ROTATE_S,
  MIN_COMPACT_ROTATE_S,
  AGENDA_TODAY,
  NWS_ALERTS,
  WEATHER_RAIN,
  isBuiltInNowPlaying,
  isBuiltInRain,
  isBuiltInScore,
  npEntity,
  setRainSource,
  setScoreSource,
  parseSportsEntity,
  sportsEntity,
  SPORTS_LEAGUES,
  emptyCondition,
  compactRotateOf,
  validateCompactRotate,
  TEMPLATE_LABELS,
  activityErrorsFromServer,
  addActivity,
  newRow,
  rowsOf,
  emptyActivity,
  moveActivity,
  removeActivity,
  setTemplateType,
  toActivityPayload,
  validateActivities,
  validateActivity,
} from './activitiesForm';

const GARAGE: Activity = {
  id: 'garage', name: 'Garage', enabled: true, entity: 'cover.garage',
  template: { type: 'text', title: 'Garage door open', subtitle: 'since_change', symbol: 'garage' },
  active_when: { type: 'ha_state', entity_id: 'cover.garage', match: { equals: 'open' }, hold_after_min: 5, max_min: null },
};
const RAIN: Activity = { ...GARAGE, id: 'rain', name: 'Rain', entity: 'sensor.rain', template: { type: 'rain', attribute: 'forecast' }, active_when: null };
const named = (id: string): Activity => ({ ...GARAGE, id, name: id });

describe('defaults', () => {
  it('starts a new activity enabled, unsaved, on the text template and its default condition', () => {
    expect(emptyActivity()).toEqual({
      id: null, name: '', enabled: true, entity: '',
      template: { type: 'text', title: '', subtitle: 'state', symbol: 'bell' }, active_when: null,
    });
  });

  it('gives each template its own defaults when the type changes, keeping name, entity and enable', () => {
    const rain = setTemplateType(GARAGE, 'rain');
    expect(rain.template).toEqual({ type: 'rain', attribute: 'forecast' });
    expect(rain).toMatchObject({ name: 'Garage', entity: 'cover.garage', enabled: true });
    expect(setTemplateType(GARAGE, 'score').template).toEqual({ type: 'score', note_attribute: null });
    expect(setTemplateType(GARAGE, 'text')).toBe(GARAGE);
  });
});

describe('order', () => {
  it('keeps list order as the priority, through add, move and remove', () => {
    const list = [named('a'), named('b'), named('c')];
    expect(moveActivity(list, 2, 0).map((a) => a.id)).toEqual(['c', 'a', 'b']);
    expect(moveActivity(list, 0, 1).map((a) => a.id)).toEqual(['b', 'a', 'c']);
    expect(removeActivity(list, 1).map((a) => a.id)).toEqual(['a', 'c']);
    expect(addActivity(list, named('d')).map((a) => a.id)).toEqual(['a', 'b', 'c', 'd']);
    expect(list.map((a) => a.id)).toEqual(['a', 'b', 'c']); // never mutated
  });
});

describe('validateActivities', () => {
  it('rejects a duplicate id at the later entry', () => {
    expect(validateActivities([named('a'), named('b'), named('a')])).toEqual({ 'activities.2.id': 'Each activity needs its own id.' });
  });

  it('leaves unsaved entries (no id yet) alone', () => {
    expect(validateActivities([emptyActivity(), emptyActivity()])).toEqual({});
  });

  it('caps the list', () => {
    const many = Array.from({ length: MAX_ACTIVITIES + 1 }, (_, i) => named(`a${i}`));
    expect(validateActivities(many).activities).toContain(String(MAX_ACTIVITIES));
  });
});

describe('validateActivity', () => {
  it('accepts a complete text activity and a rain one', () => {
    expect(validateActivity(GARAGE)).toEqual({});
    expect(validateActivity(RAIN)).toEqual({});
  });

  it('names what is missing', () => {
    const bad: Activity = { ...GARAGE, name: ' ', entity: 'nope', template: { type: 'text', title: '', subtitle: 'attribute:Bad Name', symbol: 'bell' } };
    expect(Object.keys(validateActivity(bad)).sort()).toEqual(['entity', 'name', 'template.subtitle', 'template.title']);
  });

  it('checks a rain attribute name and a score note attribute', () => {
    expect(validateActivity({ ...RAIN, template: { type: 'rain', attribute: 'Not valid' } })).toHaveProperty('template.attribute');
    expect(validateActivity({ ...RAIN, template: { type: 'score', note_attribute: 'power_play' } })).toEqual({});
    expect(validateActivity({ ...RAIN, template: { type: 'score', note_attribute: 'Power Play' } })).toHaveProperty('template.note_attribute');
  });

  it('checks a custom condition as a sensor trigger and ignores hold fields', () => {
    const noEntity = { ...GARAGE, active_when: { ...GARAGE.active_when!, entity_id: '' } };
    expect(Object.keys(validateActivity(noEntity))).toEqual(['active_when.entity_id']);
    const nan = { ...GARAGE, active_when: { ...GARAGE.active_when!, match: { above: Number.NaN } } };
    expect(Object.keys(validateActivity(nan))).toEqual(['active_when.match']);
  });
});

describe('payload and server errors', () => {
  it('trims text, resets hold fields on a condition, and drops a blank score note', () => {
    const out = toActivityPayload({
      ...GARAGE, name: ' Garage ', entity: ' cover.garage ',
      template: { type: 'text', title: ' Door ', subtitle: 'state', symbol: 'bell' },
      active_when: { ...GARAGE.active_when!, entity_id: ' cover.garage ', hold_after_min: 30, max_min: 9 },
    });
    expect(out).toMatchObject({ name: 'Garage', entity: 'cover.garage', template: { title: 'Door' } });
    expect(out.active_when).toMatchObject({ entity_id: 'cover.garage', hold_after_min: 5, max_min: null });
    expect(toActivityPayload({ ...RAIN, template: { type: 'score', note_attribute: '  ' } }).template)
      .toEqual({ type: 'score', note_attribute: null });
  });

  it('reads server errors under one activity, relative to it', () => {
    const fields = { 'activities.1.template.title': 'Too long.', 'activities.0.name': 'Nope.', 'activities.1.active_when': 'No hold.' };
    expect(activityErrorsFromServer(fields, 1)).toEqual({ 'template.title': 'Too long.', active_when: 'No hold.' });
  });
});

describe('rows: a stable client key per entry', () => {
  it('keys a saved activity by its id and mints a distinct key for each unsaved one', () => {
    const rows = [...rowsOf([named('a')]), newRow(emptyActivity()), newRow(emptyActivity())];
    expect(rows[0]?.key).toBe('a');
    expect(new Set(rows.map((r) => r.key)).size).toBe(3);
  });

  it('keeps each unsaved entry with its key through a reorder, so its picker state follows it', () => {
    const [x, y] = [newRow({ ...emptyActivity(), name: 'x' }), newRow({ ...emptyActivity(), name: 'y' })];
    const moved = moveActivity([x, y], 0, 1);
    expect(moved.map((r) => [r.key, r.activity.name])).toEqual([[y.key, 'y'], [x.key, 'x']]);
  });
});

describe('weather alerts', () => {
  const alert: Activity = { ...RAIN, id: null, name: 'Weather alerts', entity: NWS_ALERTS, template: { type: 'alert', min_severity: 'Moderate' } };

  it('reads the fixed NWS entity with a Moderate floor when the type becomes alert', () => {
    const got = setTemplateType(GARAGE, 'alert');
    expect(got.template).toEqual({ type: 'alert', min_severity: 'Moderate' });
    expect(got.entity).toBe('nws.alerts');
    expect(got).toMatchObject({ name: 'Garage', enabled: true });
  });

  it('clears the fixed entity when the type changes away, so no stale nws.alerts is kept', () => {
    expect(setTemplateType(alert, 'text').entity).toBe('');
    expect(setTemplateType(alert, 'alert')).toBe(alert);
  });

  it('is valid without picking an entity, and a wrong entity is reported', () => {
    expect(validateActivity(alert)).toEqual({});
    expect(validateActivity({ ...alert, entity: 'sensor.x' })).toHaveProperty('entity');
  });

  it('keeps the minimum severity in the payload and sends the fixed entity', () => {
    const out = toActivityPayload({ ...alert, template: { type: 'alert', min_severity: 'Severe' } });
    expect(out).toMatchObject({ entity: 'nws.alerts', template: { type: 'alert', min_severity: 'Severe' } });
  });

  it('is listed as "Weather alerts"', () => {
    expect(TEMPLATE_LABELS.alert).toBe('Weather alerts');
  });
});

describe('compact rotation', () => {
  it('defaults to 10 seconds when the server omits it', () => {
    expect(DEFAULT_COMPACT_ROTATE_S).toBe(10);
    expect(compactRotateOf({})).toBe(10);
    expect(compactRotateOf({ compact_rotate_s: 25 })).toBe(25);
  });

  it('accepts whole seconds from 5 to 60', () => {
    for (const n of [MIN_COMPACT_ROTATE_S, 10, MAX_COMPACT_ROTATE_S]) expect(validateCompactRotate(n)).toBeNull();
  });

  it('rejects anything outside 5 to 60 or not a whole number', () => {
    for (const n of [0, 4, 61, 7.5, Number.NaN]) expect(validateCompactRotate(n)).toBe('Between 5 and 60 seconds.');
  });
});

describe('the rain source', () => {
  it('reads built-in rain by its fixed entity', () => {
    expect(isBuiltInRain({ ...RAIN, entity: WEATHER_RAIN })).toBe(true);
    expect(isBuiltInRain(RAIN)).toBe(false);
    expect(isBuiltInRain({ ...GARAGE, entity: WEATHER_RAIN })).toBe(false);
  });

  it('switching to built-in fixes the entity and the forecast attribute, and back drops the id', () => {
    const builtin = setRainSource({ ...RAIN, template: { type: 'rain', attribute: 'precip' } }, 'builtin');
    expect(builtin).toMatchObject({ entity: WEATHER_RAIN, template: { type: 'rain', attribute: 'forecast' } });
    expect(setRainSource(builtin, 'ha').entity).toBe('');
    expect(setRainSource(RAIN, 'ha')).toBe(RAIN);
  });

  it('leaving built-in rain for another type does not carry weather.rain into it', () => {
    const builtin = setRainSource(RAIN, 'builtin');
    expect(setTemplateType(builtin, 'text').entity).toBe('');
    expect(setTemplateType(builtin, 'alert').entity).toBe(NWS_ALERTS);
  });

  it('a built-in rain activity is valid without picking an entity', () => {
    expect(validateActivity({ ...setRainSource(RAIN, 'builtin'), name: 'Rain' })).toEqual({});
  });
});

describe('the built-in score source', () => {
  const SCORE: Activity = { ...GARAGE, id: 'game', name: 'Game', entity: 'sensor.team_tracker', template: { type: 'score', note_attribute: null }, active_when: null };

  it('has the five leagues in a fixed order', () => {
    expect(SPORTS_LEAGUES.map((l) => l.id)).toEqual(['nba', 'nfl', 'mlb', 'nhl', 'wnba']);
  });

  it('reads and writes the entity id as league and ESPN team id', () => {
    expect(parseSportsEntity('sports.nba_18')).toEqual({ league: 'nba', teamId: '18' });
    expect(parseSportsEntity('sports.wnba_5')).toEqual({ league: 'wnba', teamId: '5' });
    expect(parseSportsEntity('sports.nhl_')).toEqual({ league: 'nhl', teamId: null }); // a league with no team yet
    expect(parseSportsEntity('sports.soccer_18')).toBeNull();
    expect(parseSportsEntity('sensor.nba_18')).toBeNull();
    expect(parseSportsEntity('sports.nba_abc')).toBeNull();
    expect(sportsEntity('nba', '18')).toBe('sports.nba_18');
    expect(sportsEntity('mlb', null)).toBe('sports.mlb_');
  });

  it('a score activity is built-in exactly when its entity is a sports id', () => {
    expect(isBuiltInScore({ ...SCORE, entity: 'sports.nba_18' })).toBe(true);
    expect(isBuiltInScore({ ...SCORE, entity: 'sports.nba_' })).toBe(true);
    expect(isBuiltInScore(SCORE)).toBe(false);
    expect(isBuiltInScore({ ...GARAGE, entity: 'sports.nba_18' })).toBe(false);
  });

  it('switching to built-in starts at the NBA with no team, and back drops the id', () => {
    const builtin = setScoreSource(SCORE, 'builtin');
    expect(builtin.entity).toBe('sports.nba_');
    expect(setScoreSource(builtin, 'builtin')).toBe(builtin);
    expect(setScoreSource(builtin, 'ha').entity).toBe('');
    expect(setScoreSource(SCORE, 'ha')).toBe(SCORE);
    expect(setScoreSource(GARAGE, 'builtin')).toBe(GARAGE); // only the score template has the choice
  });

  it('leaving a built-in score for another type does not carry the sports id into it', () => {
    const team = { ...SCORE, entity: 'sports.nba_18' };
    expect(setTemplateType(team, 'text').entity).toBe('');
    expect(setTemplateType(team, 'rain').entity).toBe('');
    expect(setTemplateType(team, 'alert').entity).toBe(NWS_ALERTS);
    expect(setTemplateType(SCORE, 'text').entity).toBe('sensor.team_tracker'); // a Home Assistant one is kept
  });

  it('a built-in team is valid with a league and a team, and asks for the team otherwise', () => {
    expect(validateActivity({ ...SCORE, entity: 'sports.nba_18' })).toEqual({});
    expect(validateActivity({ ...SCORE, entity: 'sports.nba_' })).toEqual({ entity: 'Pick a team.' });
  });

  it('the Home Assistant entity check applies only to the Home Assistant source', () => {
    expect(validateActivity({ ...SCORE, entity: '' })).toHaveProperty('entity', 'Pick a Home Assistant entity.');
    expect(validateActivity({ ...SCORE, entity: 'sports.nba_18' })).not.toHaveProperty('entity');
  });

  it('a custom condition on a built-in score starts empty, not on the sports id', () => {
    expect(emptyCondition('sports.nba_18').entity_id).toBe('');
    expect(emptyCondition('sensor.x').entity_id).toBe('sensor.x');
  });

  it('the payload carries the sports id as it is', () => {
    expect(toActivityPayload({ ...SCORE, entity: ' sports.nba_18 ' }).entity).toBe('sports.nba_18');
  });
});

describe('the built-in now playing source', () => {
  const NP: Activity = { ...GARAGE, id: 'np', name: 'Now playing', entity: 'now_playing.atv_living_room', template: { type: 'now_playing' }, active_when: null };

  it('names a player as the server does: an Apple TV by its id with underscores, an HA player by its object id', () => {
    expect(npEntity({ device_id: 'living-room' })).toBe('now_playing.atv_living_room');
    expect(npEntity({ device_id: 'den' })).toBe('now_playing.atv_den');
    expect(npEntity({ entity_id: 'media_player.kitchen_speaker' })).toBe('now_playing.ha_kitchen_speaker');
  });

  it('is built-in exactly when the template is now_playing', () => {
    expect(isBuiltInNowPlaying(NP)).toBe(true);
    expect(isBuiltInNowPlaying({ ...NP, template: { type: 'text', title: 'x', subtitle: 'state', symbol: 'bell' } })).toBe(false);
  });

  it('is labelled and starts with no options', () => {
    expect(TEMPLATE_LABELS.now_playing).toBe('Now playing');
    expect(setTemplateType({ ...GARAGE, entity: '' }, 'now_playing').template).toEqual({ type: 'now_playing' });
  });

  it('leaving it, or arriving at it, never carries an entity the other side would misread', () => {
    expect(setTemplateType(NP, 'text').entity).toBe('');
    expect(setTemplateType(NP, 'alert').entity).toBe(NWS_ALERTS);
    expect(setTemplateType(GARAGE, 'now_playing').entity).toBe('');
  });

  it('is valid with a built-in player and asks for one otherwise', () => {
    expect(validateActivity(NP)).toEqual({});
    expect(validateActivity({ ...NP, entity: 'now_playing.ha_kitchen_speaker' })).toEqual({});
    expect(validateActivity({ ...NP, entity: '' })).toEqual({ entity: 'Pick a player.' });
    expect(validateActivity({ ...NP, entity: 'media_player.kitchen_speaker' })).toEqual({ entity: 'Pick a player.' });
  });
});

describe('the next-up calendar chip', () => {
  const chip: Activity = { id: null, name: 'Next up', enabled: true, entity: AGENDA_TODAY, template: { type: 'calendar', lead_min: 30 }, active_when: null };

  it('reads the fixed agenda entity with a 30 minute lead when the type becomes calendar', () => {
    const got = setTemplateType(GARAGE, 'calendar');
    expect(got.template).toEqual({ type: 'calendar', lead_min: 30 });
    expect(got.entity).toBe(AGENDA_TODAY);
  });

  it('clears the fixed entity when the type changes away, so no stale agenda.today is kept', () => {
    expect(setTemplateType(chip, 'text').entity).toBe('');
    expect(setTemplateType(chip, 'calendar')).toBe(chip);
  });

  it('must read the agenda entity', () => {
    expect(validateActivity(chip)).toEqual({});
    expect(validateActivity({ ...chip, entity: 'sensor.x' })).toHaveProperty('entity');
  });

  it.each([5, 30, 180])('accepts a lead of %i minutes', (lead_min) => {
    expect(validateActivity({ ...chip, template: { type: 'calendar', lead_min } })).toEqual({});
  });

  it.each([4, 181, 7.5, Number.NaN])('rejects a lead of %s minutes', (lead_min) => {
    expect(validateActivity({ ...chip, template: { type: 'calendar', lead_min } })).toHaveProperty(['template.lead_min']);
  });

  it('is sent with its entity and lead', () => {
    expect(toActivityPayload(chip)).toMatchObject({ entity: AGENDA_TODAY, template: { type: 'calendar', lead_min: 30 } });
  });

  it('is listed as "Next up"', () => {
    expect(TEMPLATE_LABELS.calendar).toBe('Next up');
  });
});
