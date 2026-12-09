import { describe, expect, it } from 'vitest';
import { DEFAULT_ROTATE_MIN, validateInterval } from './rotationForm';

describe('validateInterval', () => {
  it('accepts whole minutes from 1 to 60', () => {
    for (const n of [1, DEFAULT_ROTATE_MIN, 60]) expect(validateInterval(n)).toBeNull();
  });

  it.each([0, 61, 2.5, -1, Number.NaN])('rejects %s', (n) => {
    expect(validateInterval(n)).toBe('Between 1 and 60 minutes.');
  });
});
