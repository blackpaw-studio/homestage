import { describe, expect, it } from 'vitest';
import { countChanges } from './changes';

describe('countChanges', () => {
  it('counts each changed leaf field once', () => {
    const a = { name: 'A', trigger: { type: 'sun', start: -45, end: 15 }, hours: null };
    expect(countChanges(a, a)).toBe(0);
    expect(countChanges(a, { ...a, name: 'B', trigger: { ...a.trigger, end: 20 } })).toBe(2);
  });

  it('a list counts as one field, and a field that appears or goes counts once', () => {
    expect(countChanges({ days: ['mon'] }, { days: ['mon', 'tue'] })).toBe(1);
    expect(countChanges({ hours: null }, { hours: { start: '19:00', end: '07:00' } })).toBe(1);
    expect(countChanges({ t: { type: 'sun', a: 1 } }, { t: { type: 'schedule', b: 2 } })).toBe(3);
  });
});
