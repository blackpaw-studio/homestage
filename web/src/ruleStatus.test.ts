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
  enabled: true, ha: 'connected', state: 'idle', current: null, rules: [], skip_until: null, ...over,
}) as unknown as Status;
const line = (rule: Rule, s: Partial<Status>) => ruleStatusLine(rule, status(s), NOW, TZ);

describe('ruleStatusLine', () => {
  it('playing, with its end', () => {
    const current = { rule_id: 'golden-hour', until: '2026-12-05T21:43:00Z', until_kind: 'window' };
    expect(line(SUN, { state: 'playing', current } as Partial<Status>)).toEqual({ text: 'Playing until 4:43 PM', tone: 'live' });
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
