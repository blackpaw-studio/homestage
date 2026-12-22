import { describe, expect, it } from 'vitest';
import { UNREACHABLE } from './api';
import { calendarProblem, nativeCalendarProblem, staleNotice } from './staleNotice';

const TZ = 'America/New_York';
const NOW = new Date('2026-12-21T20:00:00-05:00');

describe('stale status notice', () => {
  it('says the director is unreachable only when no answer came', () => {
    expect(staleNotice(UNREACHABLE, '2026-12-21T19:00:00-05:00', NOW, TZ))
      .toEqual({ title: 'Can’t reach the director', body: 'What you see is from 7:00 PM and may be out of date.' });
  });

  it('shows the server’s message when it answered with an error', () => {
    const notice = staleNotice('Unauthorized', '2026-12-21T19:00:00-05:00', NOW, TZ);
    expect(notice.title).toBe('Status isn’t updating');
    expect(notice.body).toContain('Unauthorized');
  });

  it('dates a timestamp that is not from today', () => {
    expect(staleNotice(UNREACHABLE, '2026-12-20T19:00:00-05:00', NOW, TZ).body).toContain('Dec 20, 7:00 PM');
  });
});

describe('calendar problem', () => {
  it.each([
    ['not found', 'Not found in Home Assistant'],
    ['unavailable', 'Unavailable in Home Assistant'],
    ['no events returned', 'Home Assistant returned nothing for it'],
    ['refused', 'Couldn’t load: refused'],
  ])('words %s', (raw, shown) => {
    expect(calendarProblem(raw)).toBe(shown);
  });
});

describe('native calendar problem', () => {
  it.each([
    ['auth failed', 'caldav', 'Sign-in failed: check the password'],
    ['auth failed', 'ics', 'The link was refused: paste a fresh one'],
    ['not found', 'caldav', 'Calendar not found'],
    ['not found', 'ics', 'The link wasn’t found'],
    ['unreachable', 'ics', 'Couldn’t reach the server'],
    ['something new', 'ics', 'Couldn’t load: something new'],
  ] as const)('words %s for %s without blaming Home Assistant', (raw, kind, shown) => {
    expect(nativeCalendarProblem(raw, kind)).toBe(shown);
  });
});
