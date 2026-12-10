import { describe, expect, it } from 'vitest';
import { clampNote, DEFAULT_ROTATE_S, durationLabel, intervalOptions, ROTATE_PRESETS_S, validateInterval } from './rotationForm';

describe('validateInterval', () => {
  it('accepts whole seconds from 15 to 3600', () => {
    for (const n of [15, DEFAULT_ROTATE_S, 3600]) expect(validateInterval(n)).toBeNull();
  });

  it.each([0, 14, 3601, 2.5, -1, Number.NaN])('rejects %s', (n) => {
    expect(validateInterval(n)).toBe('Between 15 and 3600 seconds.');
  });
});

describe('intervalOptions', () => {
  it('offers the nine presets, labelled short, and every preset round-trips through its value', () => {
    const opts = intervalOptions(300);
    expect(opts.map((o) => o.label)).toEqual(['15 s', '30 s', '1 min', '2 min', '5 min', '10 min', '15 min', '30 min', '60 min']);
    for (const o of opts) expect(intervalOptions(o.value).find((p) => p.value === o.value)).toEqual(o);
    expect(opts.map((o) => o.value)).toEqual(ROTATE_PRESETS_S);
  });

  it('shows a stored value that matches no preset as Custom (N s), first, and keeps it selectable', () => {
    const opts = intervalOptions(45);
    expect(opts[0]).toEqual({ value: 45, label: 'Custom (45 s)' });
    expect(opts).toHaveLength(10);
  });

  it('only a value outside the presets is custom', () => {
    expect(intervalOptions(420)[0]?.label).toBe('Custom (420 s)');
    expect(intervalOptions(600).some((o) => o.label.startsWith('Custom'))).toBe(false);
  });
});

describe('durationLabel', () => {
  it.each([[15, '15 s'], [90, '90 s'], [120, '2 min'], [3600, '60 min']])('%s -> %s', (s, label) => {
    expect(durationLabel(s)).toBe(label);
  });
});

describe('clampNote', () => {
  it('explains the held interval when the server clamped it', () => {
    expect(clampNote(60, true)).toContain('Playing every 1 min');
    expect(clampNote(60, true)).toContain('seamless');
  });

  it('is absent when the stored value is used as is', () => {
    expect(clampNote(15, false)).toBeNull();
  });
});
