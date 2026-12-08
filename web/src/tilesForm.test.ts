import { describe, expect, it } from 'vitest';
import type { MapTiles } from './api';
import { emptyKeyEdit, isDefaultTiles, mapKeyMissing, tilesDraft, toTilesPayload, validateTiles } from './tilesForm';

const DEFAULT = { url_template: 'https://basemaps.cartocdn.com/rastertiles/dark_all/{z}/{x}/{y}.png?key={key}', attribution: '© OpenStreetMap contributors © CARTO' };
const SAVED: MapTiles = { ...DEFAULT, api_key_set: true };

describe('validateTiles', () => {
  it('accepts the default and keyless templates with {s}', () => {
    expect(validateTiles(tilesDraft(SAVED))).toEqual({});
    expect(validateTiles({ ...tilesDraft(SAVED), url_template: 'https://{s}.tiles.example/{z}/{x}/{y}.png' })).toEqual({});
  });

  it.each([
    ['https://tiles.example.org/dark/tile.png', 'missing {z}/{x}/{y}'],
    ['ftp://tiles.example/{z}/{x}/{y}.png', 'not http(s)'],
    ['https://tiles.example/{z}/{x}/{y}.png?t={token}', 'unknown placeholder'],
    ['https://tiles.example/{z}/{x}/ {y}.png', 'a space'],
    [`https://tiles.example/${'a'.repeat(2048)}/{z}/{x}/{y}`, 'too long'],
  ])('rejects %s (%s)', (url_template) => {
    expect(validateTiles({ ...tilesDraft(SAVED), url_template })).toHaveProperty(['map_tiles.url_template']);
  });

  it('limits the attribution to 120 characters and the key to one word', () => {
    expect(validateTiles({ ...tilesDraft(SAVED), attribution: 'x'.repeat(121) })).toHaveProperty(['map_tiles.attribution']);
    expect(validateTiles({ ...tilesDraft(SAVED), key: { kind: 'set', value: 'a b' } })).toHaveProperty(['map_tiles.api_key']);
  });
});

describe('isDefaultTiles', () => {
  it('compares only the URL and attribution', () => {
    expect(isDefaultTiles(tilesDraft(SAVED), DEFAULT)).toBe(true);
    expect(isDefaultTiles({ ...tilesDraft(SAVED), attribution: '© Other' }, DEFAULT)).toBe(false);
  });
});

describe('mapKeyMissing', () => {
  it('is true only for a keyed template with no stored, typed or job-file key', () => {
    const draft = tilesDraft({ ...DEFAULT, api_key_set: false });
    expect(mapKeyMissing(draft, false)).toBe(true);
    expect(mapKeyMissing(draft, true)).toBe(false);
    expect(mapKeyMissing({ ...draft, key: { kind: 'set', value: 'abc' } }, false)).toBe(false);
    expect(mapKeyMissing(tilesDraft(SAVED), false)).toBe(false);
    expect(mapKeyMissing({ ...tilesDraft(SAVED), key: { kind: 'clear' } }, false)).toBe(true);
    expect(mapKeyMissing({ ...draft, url_template: 'https://t.example/{z}/{x}/{y}.png' }, false)).toBe(false);
  });
});

describe('toTilesPayload', () => {
  it('leaves the stored key alone unless one is typed or cleared', () => {
    expect(toTilesPayload(tilesDraft(SAVED))).toEqual(DEFAULT);
    expect(toTilesPayload({ ...tilesDraft(SAVED), key: { kind: 'set', value: ' k1 ' } })).toEqual({ ...DEFAULT, api_key: 'k1' });
    expect(toTilesPayload({ ...tilesDraft(SAVED), key: { kind: 'clear' } })).toEqual({ ...DEFAULT, api_key: '' });
  });

  it('trims the URL and attribution', () => {
    expect(toTilesPayload({ ...tilesDraft(SAVED), url_template: ` ${DEFAULT.url_template} `, attribution: ' © A ' }))
      .toEqual({ ...DEFAULT, attribution: '© A' });
  });

  it('starts with the key untouched', () => {
    expect(tilesDraft(SAVED).key).toEqual(emptyKeyEdit());
  });
});
