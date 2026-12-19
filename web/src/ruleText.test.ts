import { describe, expect, it } from 'vitest';
import type { HaEventTrigger, HaStateTrigger, NowPlayingTrigger, Rule, ScheduleTrigger, SunDay, SunTrigger, WeatherTrigger } from './api';
import {
  clock12,
  crossesMidnight,
  daysText,
  hoursText,
  inHours,
  matchPhrase,
  readback,
  sunWindow,
  triggerSummary,
} from './ruleText';

const SUN: SunTrigger = { type: 'sun', event: 'sunset', start_offset_min: -45, end_offset_min: 15 };
const SCHEDULE: ScheduleTrigger = { type: 'schedule', days: ['fri', 'sat'], start: '22:00', end: '01:00' };
const HA: HaStateTrigger = {
  type: 'ha_state', entity_id: 'binary_sensor.nursery_room_noise', match: { equals: 'on' }, hold_after_min: 5, max_min: 30,
};
const RULE: Rule = { id: 'r', name: 'R', enabled: true, source_id: 'camera', trigger: SUN, active_hours: null };
const DAY: SunDay = {
  sunrise: '2026-12-05T12:10:00Z',
  sunset: '2026-12-05T21:28:00Z',
  golden_hour_morning: { start: '2026-12-05T11:50:00Z', end: '2026-12-05T12:40:00Z' },
  golden_hour_evening: { start: '2026-12-05T20:58:00Z', end: '2026-12-05T21:48:00Z' },
};
const TZ = 'America/New_York';
const plain = (parts: readonly { text: string }[]) => parts.map((p) => p.text).join('');

describe('times and days', () => {
  it('shows 24-hour HH:MM as 12-hour local time', () => {
    expect(clock12('19:00')).toBe('7:00 PM');
    expect(clock12('00:05')).toBe('12:05 AM');
    expect(clock12('12:30')).toBe('12:30 PM');
  });

  it('names a span and whether it crosses midnight', () => {
    expect(hoursText({ start: '19:00', end: '07:00' })).toBe('7:00 PM – 7:00 AM');
    expect(crossesMidnight('22:00', '01:00')).toBe(true);
    expect(crossesMidnight('08:00', '17:00')).toBe(false);
  });

  it('names day sets the way people say them', () => {
    expect(daysText(['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'])).toBe('Every day');
    expect(daysText(['mon', 'tue', 'wed', 'thu', 'fri'])).toBe('Weekdays');
    expect(daysText(['sat', 'sun'])).toBe('Weekends');
    expect(daysText(['sat', 'fri'])).toBe('Fri, Sat');
  });

  it('tells whether a local time is inside active hours, across midnight too', () => {
    const night = { start: '19:00', end: '07:00' };
    expect(inHours(night, '2026-12-06T03:00:00Z', TZ)).toBe(true); // 10 PM
    expect(inHours(night, '2026-12-05T19:40:00Z', TZ)).toBe(false); // 2:40 PM
    expect(inHours(null, '2026-12-05T19:40:00Z', TZ)).toBe(true);
  });
});

describe('triggerSummary', () => {
  it('sun: offsets without signs, named against the event', () => {
    expect(triggerSummary(SUN)).toBe('45 min before to 15 min after sunset');
    expect(triggerSummary({ ...SUN, start_offset_min: 0, end_offset_min: 30 })).toBe('sunset to 30 min after sunset');
    expect(triggerSummary({ ...SUN, event: 'sunrise', start_offset_min: 10, end_offset_min: 40 }))
      .toBe('10 min after to 40 min after sunrise');
    expect(triggerSummary({ ...SUN, event: 'golden_hour_evening', start_offset_min: 0, end_offset_min: 0 }))
      .toBe('Evening golden hour');
    expect(triggerSummary({ ...SUN, event: 'golden_hour_morning', start_offset_min: 10, end_offset_min: -5 }))
      .toBe('Morning golden hour, 10 min after it starts to 5 min before it ends');
  });

  it('schedule: days and times', () => {
    expect(triggerSummary(SCHEDULE)).toBe('Fri, Sat · 10:00 PM – 1:00 AM');
  });

  it('sensor: the entity’s friendly name when known', () => {
    expect(triggerSummary(HA, 'Nursery room noise')).toBe('While Nursery room noise is on');
    expect(triggerSummary({ ...HA, match: { above: 55 } })).toBe('While binary_sensor.nursery_room_noise is above 55');
  });

  it('match phrase for the sensor footer and readback', () => {
    expect(matchPhrase({ equals: 'on' })).toBe('on');
    expect(matchPhrase({ below: 3.5 }, '°F')).toBe('below 3.5 °F');
    expect(matchPhrase({ any_of: ['a'] })).toBe('a');
    expect(matchPhrase({ any_of: ['a', 'b'] })).toBe('a or b');
    expect(matchPhrase({ any_of: ['a', 'b', 'c'] })).toBe('a, b or c');
  });
});

describe('sunWindow', () => {
  it('adds the offsets to the event, or to each edge of a golden hour', () => {
    expect(sunWindow(SUN, DAY)).toEqual({ start: '2026-12-05T20:43:00.000Z', end: '2026-12-05T21:43:00.000Z' });
    expect(sunWindow({ ...SUN, event: 'golden_hour_evening', start_offset_min: 10, end_offset_min: -10 }, DAY))
      .toEqual({ start: '2026-12-05T21:08:00.000Z', end: '2026-12-05T21:38:00.000Z' });
  });

  it('is null when the window comes out empty or the sun has no such event', () => {
    expect(sunWindow({ ...SUN, start_offset_min: 15, end_offset_min: 15 }, DAY)).toBeNull();
    expect(sunWindow({ ...SUN, event: 'golden_hour_morning' }, { ...DAY, golden_hour_morning: null })).toBeNull();
  });
});

describe('readback', () => {
  const rule = (over: Partial<Rule>): Rule => ({
    id: 'r', name: 'R', enabled: true, source_id: 'sky', trigger: SUN, active_hours: null, ...over,
  });

  it('sun', () => {
    expect(plain(readback(rule({}), 'Camera'))).toBe('Plays Camera from 45 min before sunset to 15 min after.');
  });

  it('schedule', () => {
    expect(plain(readback(rule({ trigger: SCHEDULE }), 'Camera')))
      .toBe('Plays Camera on Fri, Sat, 10:00 PM to 1:00 AM the next morning.');
    expect(plain(readback(rule({ trigger: { ...SCHEDULE, days: [] } }), 'Camera'))).toBe('Plays Camera on no days yet.');
  });

  it('sensor, with hours, hold and cap; and the source names are bold', () => {
    const parts = readback(rule({ trigger: HA, active_hours: { start: '19:00', end: '07:00' } }), 'Nursery cam', 'Nursery room noise');
    expect(plain(parts)).toBe(
      'Plays Nursery cam while Nursery room noise is on, between 7:00 PM and 7:00 AM. '
      + 'It keeps playing for 5 min after it stops matching, and never longer than 30 min at a time.',
    );
    expect(parts.filter((p) => p.bold).map((p) => p.text)).toEqual(['Nursery cam', 'Nursery room noise', 'on']);
  });

  it('sensor with an expiry says when the show ends after the time passes', () => {
    const expires = { entity: 'sensor.order_eta', attribute: 'eta', after_min: 5 };
    const text = (after_min: number, attribute: string | null = 'eta') => plain(readback(
      rule({ trigger: { ...HA, max_min: null, expires: { ...expires, attribute, after_min } } }), 'Delivery', 'Order'));
    expect(text(5)).toBe('Plays Delivery while Order is on. It keeps playing for 5 min after it stops matching, '
      + 'and ends 5 min after the eta time in sensor.order_eta.');
    expect(text(0, null)).toBe('Plays Delivery while Order is on. It keeps playing for 5 min after it stops matching, '
      + 'and ends when the time in sensor.order_eta passes.');
  });
});

describe('the Now Playing trigger', () => {
  const NP: NowPlayingTrigger = { type: 'now_playing', device_id: 'living-room', apps: [], hold_after_min: 5, max_min: null };
  const RULE: Rule = { id: 'tv', name: 'TV time', enabled: true, source_id: 'tv-time', trigger: NP, active_hours: null };
  const names = { 'com.apple.TVWatchList': 'Apple TV+', 'com.disney.disneyplus': 'Disney+', 'com.plexapp.plex': 'Plex' };

  it('summarizes by device and apps, as the Dashboard’s Up next shows it', () => {
    expect(triggerSummary(NP, 'Living Room')).toBe('While Living Room plays');
    expect(triggerSummary({ ...NP, apps: ['com.plexapp.plex'] }, 'Living Room', names)).toBe('While Living Room plays · Plex');
    expect(triggerSummary({ ...NP, apps: ['a', 'b', 'c'] })).toBe('While living-room plays · 3 apps');
  });

  it('reads any app back with the hold', () => {
    expect(plain(readback(RULE, 'TV time', 'Living Room Apple TV'))).toBe(
      'Plays TV time while Living Room Apple TV plays anything. '
      + 'It keeps playing for 5 min after it pauses, stops or switches app.',
    );
  });

  it('names the apps in bold, says other apps don’t start it, and adds hours and the cap', () => {
    const rule: Rule = {
      ...RULE,
      trigger: { ...NP, apps: ['com.apple.TVWatchList', 'com.disney.disneyplus', 'com.plexapp.plex'], max_min: 90 },
      active_hours: { start: '18:00', end: '23:00' },
    };
    const parts = readback(rule, 'TV time', 'Living Room Apple TV', '', names);
    expect(plain(parts)).toBe(
      'Plays TV time while Living Room Apple TV plays in Apple TV+, Disney+ or Plex, between 6:00 PM and 11:00 PM. '
      + 'Other apps don’t start it. It keeps playing for 5 min after it pauses, stops or switches app, '
      + 'and never longer than 90 min at a time.',
    );
    expect(parts.filter((p) => p.bold).map((p) => p.text)).toEqual(
      ['TV time', 'Living Room Apple TV', 'Apple TV+', 'Disney+', 'Plex'],
    );
  });

  it('falls back to the bundle id for an app with no known name', () => {
    expect(plain(readback({ ...RULE, trigger: { ...NP, apps: ['com.x'] } }, 'TV time', 'Den'))).toContain('plays in com.x.');
  });
});


describe('weather triggers in words', () => {
  const alert = (min_severity: 'moderate' | 'severe' | 'extreme'): WeatherTrigger =>
    ({ type: 'weather', condition: 'alert', min_severity, hold_after_min: 5, max_min: null });
  const raining: WeatherTrigger = { type: 'weather', condition: 'raining', hold_after_min: 5, max_min: null };
  const within = (n: number): WeatherTrigger =>
    ({ type: 'weather', condition: 'rain_within', within_min: n, hold_after_min: 5, max_min: null });

  it('summarises each condition in one line', () => {
    expect(triggerSummary(alert('severe'))).toBe('Weather alert ≥ Severe');
    expect(triggerSummary(alert('moderate'))).toBe('Weather alert ≥ Moderate');
    expect(triggerSummary(alert('extreme'))).toBe('Weather alert ≥ Extreme');
    expect(triggerSummary(raining)).toBe('Raining now');
    expect(triggerSummary(within(30))).toBe('Rain within 30 min');
  });

  it('reads back what the rule does, with its hold and cap', () => {
    const rule = (trigger: WeatherTrigger): Rule => ({ ...RULE, trigger });
    const text = (trigger: WeatherTrigger) => readback(rule(trigger), 'Camera').map((p) => p.text).join('');
    expect(text(alert('severe'))).toBe('Plays Camera while a weather alert is Severe or worse. It keeps playing for 5 min after the alert clears.');
    expect(text(alert('extreme'))).toContain('while a weather alert is Extreme.');
    expect(text(raining)).toBe('Plays Camera while it is raining. It keeps playing for 5 min after the rain stops.');
    expect(text({ ...within(15), max_min: 60 })).toBe('Plays Camera when rain is expected within 15 min, or it is raining. It keeps playing for 5 min after the rain stops, and never longer than 60 min at a time.');
  });
});

describe('sports triggers in words', () => {
  const game = { type: 'sports', team: 'sports.nba_18' } as const;

  it('names the team when the name is known, and the league and id when it is not', () => {
    expect(triggerSummary(game, 'New York Knicks')).toBe('While New York Knicks’ game is live');
    expect(triggerSummary(game)).toBe('While NBA team 18’s game is live');
  });

  it('reads back that it stops when the game ends', () => {
    const text = readback({ ...RULE, trigger: game }, 'Camera', 'Knicks').map((p) => p.text).join('');
    expect(text).toBe('Plays Camera while Knicks’ game is live. It stops when the game ends.');
  });
});


describe('ha_event text', () => {
  const BELL: HaEventTrigger = { type: 'ha_event', entity_id: 'event.nv_smart', event_types: ['person'], show_for_s: 30 };

  it('summarises the entity, its types and the show time', () => {
    expect(triggerSummary(BELL, 'Navy Yard Smart detection')).toBe('Navy Yard Smart detection: person, 30 s');
    expect(triggerSummary({ ...BELL, event_types: ['person', 'vehicle'] }, 'Cam')).toBe('Cam: person, vehicle, 30 s');
  });

  it('leaves the types out when every type counts, and falls back to the entity id', () => {
    expect(triggerSummary({ ...BELL, event_types: null, show_for_s: 45 })).toBe('event.nv_smart, 45 s');
  });

  it('reads back what pops up and for how long', () => {
    const text = plain(readback({ ...RULE, trigger: BELL }, 'Navy Yard', 'Smart detection'));
    expect(text).toBe('Plays Navy Yard for 30 s when Smart detection reports person, then goes back to what was playing.');
  });
});
