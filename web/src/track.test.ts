import { describe, expect, it } from 'vitest';
import { NIGHT, nightWindows, sunTrack } from './track';

describe('nightWindows (12 PM → 12 PM rail)', () => {
  it('keeps a window that crosses midnight as one bar', () => {
    expect(nightWindows('22:00', '01:00')).toEqual([[1320, 1500]]);
    expect(nightWindows('19:00', '07:00')).toEqual([[1140, 1860]]);
  });

  it('splits a window that crosses noon at the rail’s ends', () => {
    expect(nightWindows('10:00', '14:00')).toEqual([[2040, NIGHT.start + NIGHT.span], [NIGHT.start, 840]]);
  });

  it('an afternoon window stays as is', () => {
    expect(nightWindows('13:00', '17:30')).toEqual([[780, 1050]]);
  });
});

describe('sunTrack', () => {
  it('one hour either side of the window, rounded to hours, at least five hours wide', () => {
    const t = sunTrack('2026-12-05T20:43:00Z', '2026-12-05T21:43:00Z', 'America/New_York');
    expect([t.start, t.span]).toEqual([14 * 60, 5 * 60]);
    expect(t.labels).toEqual(['2 PM', '3 PM', '4 PM', '5 PM', '6 PM', '7 PM']);
  });
});
