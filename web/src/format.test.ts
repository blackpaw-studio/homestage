import { describe, expect, it } from 'vitest';
import { fmtVersion, fromZonedLocal, toZonedLocal } from './format';

const TZ = 'America/New_York';

describe('zoned local time inputs', () => {
  it('reads a datetime-local value in the given zone, not the browser’s', () => {
    expect(fromZonedLocal('2026-12-05T18:52', TZ)?.toISOString()).toBe('2026-12-05T23:52:00.000Z');
    expect(fromZonedLocal('2026-07-05T18:52', TZ)?.toISOString()).toBe('2026-07-05T22:52:00.000Z'); // DST
  });

  it('round-trips through the zone', () => {
    const moment = new Date('2026-12-05T23:52:00Z');
    expect(toZonedLocal(moment, TZ)).toBe('2026-12-05T18:52');
    expect(fromZonedLocal(toZonedLocal(moment, TZ), TZ)).toEqual(moment);
  });

  it('rejects text that is not a local date and time', () => {
    expect(fromZonedLocal('', TZ)).toBeNull();
    expect(fromZonedLocal('2026-13-45T99:99', TZ)).toBeNull();
    expect(fromZonedLocal('soon', TZ)).toBeNull();
  });
});

describe('fmtVersion', () => {
  it('marks a release version with a v', () => {
    expect(fmtVersion('0.2.0')).toBe('v0.2.0');
    expect(fmtVersion('0.2.0-alpha.1')).toBe('v0.2.0-alpha.1');
  });

  it('leaves a commit sha or dev build as it is', () => {
    expect(fmtVersion('3a74a09')).toBe('3a74a09');
    expect(fmtVersion('1234567')).toBe('1234567');
    expect(fmtVersion('dev')).toBe('dev');
  });
});
