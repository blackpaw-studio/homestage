import { describe, expect, it } from 'vitest';
import type { HaStateTrigger, NowPlayingTrigger, SunDay } from './api';
import { nowPlayingFoot, scheduleFoot, sensorFoot, sunFoot, unitOf } from './ruleFoot';
import type { TextPart } from './ruleText';

const plain = (parts: readonly TextPart[]) => parts.map((p) => (p.bold ? `**${p.text}**` : p.text)).join('');
const TZ = 'America/New_York';
const DEC5: SunDay = {
  sunrise: '2026-12-05T12:07:00Z',
  sunset: '2026-12-05T21:28:00Z',
  golden_hour_morning: { start: '2026-12-05T12:07:00Z', end: '2026-12-05T12:52:00Z' },
  golden_hour_evening: { start: '2026-12-05T20:43:00Z', end: '2026-12-05T21:28:00Z' },
};
const sensor = (over: Partial<HaStateTrigger>): HaStateTrigger => ({
  type: 'ha_state', entity_id: 'binary_sensor.noise', match: { equals: 'on' }, hold_after_min: 5, max_min: 30, ...over,
});

describe('sunFoot', () => {
  it('names today’s window and the event time', () => {
    const t = { type: 'sun', event: 'sunset', start_offset_min: -45, end_offset_min: 15 } as const;
    expect(plain(sunFoot(t, DEC5, TZ))).toBe('Today **3:43 – 4:43 PM** · sunset 4:28 PM. Each offset can be up to 240 min.');
  });

  it('a golden hour names its span; an empty window says so', () => {
    const gh = { type: 'sun', event: 'golden_hour_evening', start_offset_min: 0, end_offset_min: 0 } as const;
    expect(plain(sunFoot(gh, DEC5, TZ))).toBe('Today **3:43 – 4:28 PM** · golden hour 3:43 – 4:28 PM. Each offset can be up to 240 min.');
    const none = { type: 'sun', event: 'sunset', start_offset_min: 10, end_offset_min: 5 } as const;
    expect(plain(sunFoot(none, DEC5, TZ))).toBe('No window today with these offsets. Each offset can be up to 240 min.');
  });
});

describe('scheduleFoot', () => {
  it('explains a window that crosses midnight, from the last day picked', () => {
    const t = { type: 'schedule', days: ['fri', 'sat'], start: '22:00', end: '01:00' } as const;
    expect(plain(scheduleFoot(t))).toBe('Ends at **1:00 AM the next morning**. A window that starts Saturday night ends early Sunday.');
  });

  it('a same-day window states its hours', () => {
    const t = { type: 'schedule', days: ['mon'], start: '18:00', end: '19:00' } as const;
    expect(plain(scheduleFoot(t))).toBe('Plays **6:00 PM – 7:00 PM** on each day you pick.');
  });
});

describe('sensorFoot', () => {
  it('spells out start, end, cap and re-arm for an on/off sensor', () => {
    expect(plain(sensorFoot(sensor({}), ''))).toBe(
      'Starts when it turns **on**. Ends 5 min after it turns off, or 30 min after it started, whichever is first. '
      + 'After a 30-min cutoff it waits for the sensor to turn off before it can start again.',
    );
    expect(plain(sensorFoot(sensor({ max_min: null, hold_after_min: 0 }), ''))).toBe('Starts when it turns **on**. Ends as soon as it turns off.');
  });

  it('numeric conditions add the not-a-number rule', () => {
    expect(plain(sensorFoot(sensor({ match: { above: 55 }, max_min: null }), 'dB'))).toBe(
      'Starts when it goes **above 55 dB**. A state that isn’t a number never matches. Ends 5 min after it drops back.',
    );
  });
});

describe('unitOf', () => {
  it('reads the unit off a numeric state, and nothing off a word', () => {
    expect(unitOf('41 dB')).toBe('dB');
    expect(unitOf('68.4 °F')).toBe('°F');
    expect(unitOf('-3')).toBe('');
    expect(unitOf('off')).toBe('');
  });
});

describe('nowPlayingFoot', () => {
  const np = (over: Partial<Pick<NowPlayingTrigger, 'apps' | 'hold_after_min' | 'max_min'>>): NowPlayingTrigger => ({
    type: 'now_playing', device_id: 'living-room', apps: [], hold_after_min: 5, max_min: null, ...over,
  });
  const names = { 'com.apple.TVWatchList': 'Apple TV+', 'com.disney.disneyplus': 'Disney+', 'com.plexapp.plex': 'Plex' };

  it('any app: starts whenever it plays, ends after the hold', () => {
    expect(plain(nowPlayingFoot(np({}), 'Living Room Apple TV', names))).toBe(
      'Starts whenever Living Room Apple TV plays anything. Ends 5 min after it pauses or stops.',
    );
    expect(plain(nowPlayingFoot(np({ hold_after_min: 0 }), 'Den', names))).toMatch(/Ends as soon as it pauses or stops\.$/);
  });

  it('chosen apps: names them in bold, says other apps don’t start it, and ends on switching away', () => {
    const apps = ['com.apple.TVWatchList', 'com.disney.disneyplus', 'com.plexapp.plex'];
    expect(plain(nowPlayingFoot(np({ apps }), 'Living Room Apple TV', names))).toBe(
      'Starts when Living Room Apple TV plays in **Apple TV+**, **Disney+** or **Plex**. Other apps don’t start it. '
      + 'Ends 5 min after it pauses, stops or switches to an app not on the list.',
    );
  });

  it('adds the cap and its re-arm', () => {
    expect(plain(nowPlayingFoot(np({ max_min: 90 }), 'Den', names))).toBe(
      'Starts whenever Den plays anything. Ends 5 min after it pauses or stops, or 90 min after it started, whichever is first. '
      + 'After a 90-min cutoff it waits for Den to stop playing before it can start again.',
    );
  });
});
