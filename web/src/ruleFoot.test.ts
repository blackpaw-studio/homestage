import { describe, expect, it } from 'vitest';
import type { HaStateTrigger, NowPlayingTrigger, SunDay, WeatherTrigger } from './api';
import { nowPlayingFoot, scheduleFoot, sensorFoot, sunFoot, unitOf, weatherFoot, weatherSourceNote } from './ruleFoot';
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
  it('adds the expiry, and that it waits for the sensor to clear before it can start again', () => {
    const expires = { entity: 'sensor.order_eta', attribute: 'eta', after_min: 5 };
    expect(plain(sensorFoot(sensor({ max_min: null, expires }), ''))).toBe(
      'Starts when it turns **on**. Ends 5 min after it turns off. It also ends 5 min after the eta time in sensor.order_eta; '
      + 'after that it waits for the sensor to turn off before it can start again.');
    expect(plain(sensorFoot(sensor({ max_min: null, hold_after_min: 0, expires: { ...expires, attribute: null, after_min: 0 } }), ''))).toContain(
      'It also ends when the time in sensor.order_eta passes;');
    expect(plain(sensorFoot(sensor({ expires: null }), ''))).not.toContain('also ends');
  });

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

describe('sensorFoot with a list of states', () => {
  it('starts on any of them and ends once it leaves them all', () => {
    expect(plain(sensorFoot(sensor({ match: { any_of: ['out_for_delivery', 'arriving_soon'] }, max_min: null }), ''))).toBe(
      'Starts when it turns one of **out_for_delivery or arriving_soon**. Ends 5 min after it stops being any of them.',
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


describe('weather rule footer and source note', () => {
  const trigger = (over: object): WeatherTrigger =>
    ({ type: 'weather', condition: 'alert', min_severity: 'severe', hold_after_min: 5, max_min: null, ...over }) as WeatherTrigger;

  it('weatherFoot says when it starts and ends', () => {
    expect(plain(weatherFoot(trigger({})))).toBe('Starts when an NWS alert of **Severe** or worse is active. Ends 5 min after the alert clears.');
    expect(plain(weatherFoot(trigger({ min_severity: 'extreme', hold_after_min: 0 })))).toContain('**Extreme** alert is active. Ends as soon as the alert clears.');
    expect(plain(weatherFoot(trigger({ condition: 'raining', min_severity: undefined, max_min: 45 }))))
      .toBe('Starts when it is raining. Ends 5 min after the rain stops, or 45 min after it started, whichever is first. After a 45-min cutoff it waits for the rain to stop before it can start again.');
    expect(plain(weatherFoot(trigger({ condition: 'rain_within', min_severity: undefined, within_min: 30 }))))
      .toBe('Starts when rain is expected within **30 min**, or it is already raining. Ends 5 min after the rain stops.');
  });

  it('the source note names what is missing, and is silent when the data is there', () => {
    const ok = { alerts: 'ok', rain: 'ok' } as const;
    expect(weatherSourceNote(trigger({}), ok)).toBeNull();
    expect(weatherSourceNote(trigger({}), { ...ok, alerts: 'not_covered' })).toBe('The NWS doesn’t cover this location, so this rule won’t match.');
    expect(weatherSourceNote(trigger({}), { ...ok, alerts: 'waiting' })).toBe('No alert data yet.');
    expect(weatherSourceNote(trigger({ condition: 'raining' }), { ...ok, rain: 'waiting' })).toBe('No rain data yet.');
    expect(weatherSourceNote(trigger({ condition: 'rain_within', within_min: 30 }), { alerts: 'not_covered', rain: 'ok' })).toBeNull();
  });
});
