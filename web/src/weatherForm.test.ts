import { describe, expect, it } from 'vitest';
import type { WeatherSettings } from './api';
import {
  keyStatus, removeKey, replaceKey, keepKey, toWeatherPayload, validateWeather, weatherChanged, weatherDraft, weatherCheckMessage,
} from './weatherForm';

const SAVED: WeatherSettings = { provider: 'auto', key_set: true, key_hint: 'abcd' };
const KEY = 'pw_0123456789abcdef';

describe('weatherDraft', () => {
  it('starts from the default when the server sends nothing', () => {
    expect(weatherDraft(undefined)).toMatchObject({ provider: 'auto', keySet: false, keyHint: null, key: { kind: 'keep' } });
  });

  it('reads a saved key as set, with only its hint', () => {
    expect(weatherDraft(SAVED)).toMatchObject({ provider: 'auto', keySet: true, keyHint: 'abcd' });
  });
});

describe('the key', () => {
  it('shows "Key set ••••abcd" for a saved key and says nothing without one', () => {
    expect(keyStatus(weatherDraft(SAVED))).toBe('Key set ••••abcd');
    expect(keyStatus(weatherDraft(undefined))).toBeNull();
  });

  it('says a removal or replacement is pending', () => {
    expect(keyStatus(removeKey(weatherDraft(SAVED)))).toBe('Key will be removed on save');
    expect(keyStatus(replaceKey(weatherDraft(SAVED), KEY))).toBe('New key on save');
  });

  it('Keep undoes a removal, and an empty replacement is no replacement', () => {
    const removed = removeKey(weatherDraft(SAVED));
    expect(keepKey(removed).key).toEqual({ kind: 'keep' });
    expect(replaceKey(weatherDraft(SAVED), '  ').key).toEqual({ kind: 'keep' });
  });
});

describe('validateWeather', () => {
  it('accepts an untouched draft and a well-formed key', () => {
    expect(validateWeather(weatherDraft(SAVED))).toEqual({});
    expect(validateWeather(replaceKey(weatherDraft(undefined), KEY))).toEqual({});
  });

  it.each(['short', 'has space inside', 'x'.repeat(129)])('refuses the key %#', (bad) => {
    expect(Object.keys(validateWeather(replaceKey(weatherDraft(undefined), bad)))).toEqual(['weather.pirate_weather_key']);
  });
});

describe('toWeatherPayload', () => {
  const original = weatherDraft(SAVED);

  it('leaves weather out when nothing changed, so the saved key stays', () => {
    expect(weatherChanged(original, original)).toBe(false);
    expect(toWeatherPayload(original, original)).toBeUndefined();
  });

  it('sends only the provider when the key is untouched (absent keeps it)', () => {
    const draft = { ...original, provider: 'open-meteo' as const };
    expect(toWeatherPayload(draft, original)).toEqual({ provider: 'open-meteo' });
  });

  it('sends the new key on a replacement', () => {
    expect(toWeatherPayload(replaceKey(original, ` ${KEY} `), original)).toEqual({ provider: 'auto', pirate_weather_key: KEY });
  });

  it('sends an empty key on a removal', () => {
    expect(toWeatherPayload(removeKey(original), original)).toEqual({ provider: 'auto', pirate_weather_key: '' });
  });
});

describe('weatherCheckMessage', () => {
  it('reports the test call after a save, and nothing when no key was tested', () => {
    expect(weatherCheckMessage('ok')).toMatch(/works/);
    expect(weatherCheckMessage('unverified')).toMatch(/couldn.t check/i);
    expect(weatherCheckMessage(undefined)).toBeNull();
  });
});
