import { describe, expect, it } from 'vitest';
import { MAX_ICON_BYTES, sourceLabel, storefrontError, tooLargeError } from './appIconsModel';

describe('sourceLabel', () => {
  it('says where the shown icon comes from', () => {
    expect(sourceLabel('upload')).toBe('Uploaded');
    expect(sourceLabel('itunes')).toBe('App Store');
    expect(sourceLabel(null)).toBe('No icon yet · the card shows the name alone');
  });
});

describe('storefrontError', () => {
  it('accepts a two-letter lowercase country code', () => {
    expect(storefrontError('us')).toBeNull();
    expect(storefrontError('gb')).toBeNull();
  });
  it.each(['', 'u', 'usa', 'US', 'u1', ' us'])('refuses %j', (value) => {
    expect(storefrontError(value)).toBe('Use a two-letter country code, like us or gb.');
  });
});

describe('tooLargeError', () => {
  it('refuses a file over 1 MB before it is sent', () => {
    expect(tooLargeError(MAX_ICON_BYTES)).toBeNull();
    expect(tooLargeError(MAX_ICON_BYTES + 1)).toBe('That file is over 1 MB. Use a smaller PNG or JPEG.');
  });
  it('refuses an empty file', () => {
    expect(tooLargeError(0)).toBe('That file is empty.');
  });
});
