import { describe, expect, it } from 'vitest';
import type { Rule, Status } from './api';
import { ruleStatusLine } from './ruleStatus';

const TZ = 'America/New_York';
const NOW = new Date('2026-12-05T21:12:00Z'); // 4:12 PM
const SUN: Rule = {
  id: 'golden-hour', name: 'Golden hour', enabled: true, source_id: 'camera', active_hours: null,
  trigger: { type: 'sun', event: 'sunset', start_offset_min: -45, end_offset_min: 15 },
};
const HA: Rule = {
  id: 'nursery-noise', name: 'Nursery noise', enabled: true, source_id: 'sky', active_hours: { start: '19:00', end: '07:00' },
  trigger: { type: 'ha_state', entity_id: 'binary_sensor.x', match: { equals: 'on' }, hold_after_min: 5, max_min: null },
};
const status = (over: Partial<Status>) => ({
  enabled: true, ha: 'connected', state: 'idle', current: null, rules: [], skip_until: null,
  weather: { alerts: 'ok', rain: 'ok' }, ...over,
}) as unknown as Status;
const line = (rule: Rule, s: Partial<Status>) => ruleStatusLine(rule, status(s), NOW, TZ);

describe('ruleStatusLine', () => {
  it('playing, with its end', () => {
    const current = { rule_id: 'golden-hour', until: '2026-12-05T21:43:00Z', until_kind: 'window' };
    expect(line(SUN, { state: 'playing', current } as Partial<Status>)).toEqual({ text: 'Playing until 4:43 PM', tone: 'live' });
  });

  it('waiting for the HomeView, whatever would end it', () => {
    const current = { rule_id: 'golden-hour', until: '2026-12-05T21:43:00Z', until_kind: 'window' };
    expect(line(SUN, { state: 'waiting', current } as Partial<Status>)).toEqual({ text: 'Waiting for the HomeView', tone: '' });
  });

  it('waits for setup while no receiver is set up or the wizard has it', () => {
    expect(line(SUN, { state: 'unconfigured' })).toEqual({ text: 'Waiting for setup', tone: 'off' });
    expect(line(HA, { state: 'setup' })).toEqual({ text: 'Waiting for setup', tone: 'off' });
  });

  it('off, and rules off', () => {
    expect(line({ ...SUN, enabled: false }, {})).toEqual({ text: 'Off', tone: 'off' });
    expect(line(SUN, { enabled: false })).toEqual({ text: 'Rules are off', tone: 'off' });
  });

  it('sensor rules: waiting with their hours, or red while HA is down', () => {
    expect(line(HA, {})).toEqual({ text: 'Waiting on sensor · from 7:00 PM', tone: '' });
    expect(line(HA, { ha: 'disconnected' })).toEqual({ text: 'Can’t match while Home Assistant is disconnected', tone: 'error' });
    expect(line(HA, { ha: 'unconfigured' })).toEqual({ text: 'Can’t match until Home Assistant is configured', tone: 'error' });
  });

  it('an agenda rule is not blocked while Home Assistant is unconfigured', () => {
    const agenda: Rule = { ...HA, trigger: { type: 'ha_state', entity_id: 'agenda.today', match: { above: 0 }, hold_after_min: 0, max_min: null } };
    for (const ha of ['unconfigured', 'disconnected'] as const) {
      expect(line(agenda, { ha })).toEqual({ text: 'Waiting on your calendars · from 7:00 PM', tone: '' });
    }
  });

  it('pop-up rules: waiting on the event with their hours, red while HA is down, playing until the window ends', () => {
    const bell: Rule = {
      ...HA, id: 'bell', trigger: { type: 'ha_event', entity_id: 'event.doorbell', event_types: null, show_for_s: 30 },
    };
    expect(line(bell, {})).toEqual({ text: 'Waiting on event · from 7:00 PM', tone: '' });
    expect(line(bell, { ha: 'disconnected' })).toEqual({ text: 'Can’t match while Home Assistant is disconnected', tone: 'error' });
    const current = { rule_id: 'bell', until: '2026-12-05T21:12:30Z', until_kind: 'window' };
    expect(line(bell, { state: 'playing', current } as Partial<Status>)).toEqual({ text: 'Playing until 4:12 PM', tone: 'live' });
  });

  it('timed rules: the next start from the outlook', () => {
    expect(line(SUN, { rules: [{ rule_id: 'golden-hour', at: '2026-12-06T20:43:00Z' }] }))
      .toEqual({ text: 'Next tomorrow at 3:43 PM', tone: '' });
    expect(line(SUN, { rules: [] })).toEqual({ text: 'Nothing in the next few days', tone: '' });
  });

  it('Now Playing rules: waiting on the Apple TV with their hours, HA or not; playing while it plays', () => {
    const tv: Rule = {
      ...HA, id: 'tv-time',
      trigger: { type: 'now_playing', device_id: 'living-room', apps: [], hold_after_min: 5, max_min: null },
    };
    expect(line(tv, { ha: 'disconnected' })).toEqual({ text: 'Waiting on the Apple TV · from 7:00 PM', tone: '' });
    const current = { rule_id: 'tv-time', until: null, until_kind: 'sensor' };
    expect(line(tv, { state: 'playing', current } as Partial<Status>)).toEqual({ text: 'Playing while the Apple TV plays', tone: 'live' });
  });
});

describe('ruleStatusLine while rotating', () => {
  const current = { rule_id: 'golden-hour', until: '2026-12-05T21:43:00Z', until_kind: 'rotation',
    rotation: { index: 2, count: 3, next_rule_id: 'x', slot_ends_at: '2026-12-05T21:43:00Z' } };

  it('marks the rule on screen with its slot', () => {
    expect(line(SUN, { state: 'playing', current } as Partial<Status>)).toEqual({ text: 'Rotating · 2 of 3', tone: 'live' });
  });

  it('leaves the other rules on their usual line', () => {
    expect(line(HA, { state: 'playing', current } as Partial<Status>).tone).not.toBe('live');
  });
});


describe('weather rules', () => {
  const storm: Rule = {
    ...HA, id: 'storm', active_hours: null,
    trigger: { type: 'weather', condition: 'alert', min_severity: 'severe', hold_after_min: 5, max_min: null },
  };
  const rain: Rule = { ...storm, trigger: { type: 'weather', condition: 'raining', hold_after_min: 5, max_min: null } };

  const within: Rule = { ...storm, trigger: { type: 'weather', condition: 'rain_within', within_min: 30, hold_after_min: 5, max_min: null } };
  const extreme: Rule = { ...storm, trigger: { type: 'weather', condition: 'alert', min_severity: 'extreme', hold_after_min: 5, max_min: null } };

  it('say which condition is unmet when the data is fine, with the rule’s hours', () => {
    expect(line(storm, {})).toEqual({ text: 'No Severe-or-worse alerts', tone: '' });
    expect(line(extreme, {}).text).toBe('No Extreme alerts');
    expect(line(rain, {}).text).toBe('Waiting for rain');
    expect(line(within, {}).text).toBe('Waiting for rain');
    expect(line({ ...storm, active_hours: HA.active_hours }, { ha: 'disconnected' }))
      .toEqual({ text: 'No Severe-or-worse alerts · from 7:00 PM', tone: '' });
  });

  it('say so when the source has no data, apart from an unmet condition', () => {
    expect(line(storm, { weather: { alerts: 'not_covered', rain: 'ok' } }))
      .toEqual({ text: 'NWS doesn’t cover this location', tone: 'error' });
    expect(line(storm, { weather: { alerts: 'waiting', rain: 'ok' } }).text).toBe('No alert data yet');
    expect(line(rain, { weather: { alerts: 'ok', rain: 'waiting' } }).text).toBe('No rain data yet');
    expect(line(within, { weather: { alerts: 'ok', rain: 'waiting' } }).text).toBe('No rain data yet');
  });

  it('ignore the other source’s outage', () => {
    expect(line(rain, { weather: { alerts: 'not_covered', rain: 'ok' } }).text).toBe('Waiting for rain');
    expect(line(storm, { weather: { alerts: 'ok', rain: 'waiting' } }).text).toBe('No Severe-or-worse alerts');
  });

  it('play while the weather matches', () => {
    const current = { rule_id: 'storm', until: null, until_kind: 'sensor' };
    expect(line(storm, { state: 'playing', current } as Partial<Status>)).toEqual({ text: 'Playing while the weather matches', tone: 'live' });
  });
});

describe('sports rules', () => {
  const game: Rule = { ...HA, id: 'game', trigger: { type: 'sports', team: 'sports.nba_18' }, active_hours: null };

  it('wait for the game, with the rule’s hours, and never claim a sensor or a schedule', () => {
    expect(line(game, {})).toEqual({ text: 'Waiting for the game', tone: '' });
    expect(line({ ...game, active_hours: HA.active_hours }, {})).toEqual({ text: 'Waiting for the game · from 7:00 PM', tone: '' });
  });

  it('play while the game is live', () => {
    const current = { rule_id: 'game', until: null, until_kind: 'sensor' };
    expect(line(game, { state: 'playing', current } as Partial<Status>)).toEqual({ text: 'Playing while the game is live', tone: 'live' });
  });
});

describe('a playing agenda rule', () => {
  it('is held by the agenda, not a sensor', () => {
    const rule: Rule = {
      id: 'agenda', name: 'Agenda', enabled: true, source_id: 'camera', active_hours: null,
      trigger: { type: 'ha_state', entity_id: 'agenda.today', match: { above: 0 }, hold_after_min: 0, max_min: null },
    };
    const s = {
      state: 'playing', enabled: true, rules: [],
      current: { rule_id: 'agenda', until_kind: 'sensor', until: null },
    } as unknown as Status;
    expect(ruleStatusLine(rule, s, new Date('2026-12-05T17:00:00Z'), 'America/New_York').text).toBe('Playing while the agenda matches');
  });
});
