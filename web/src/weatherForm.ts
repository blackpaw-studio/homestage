// Settings › Weather form logic: the provider and a write-only Pirate Weather key (leave it, replace it or remove
// it), validation mirrored from director/weather/config.py, and the PUT payload.
import type { WeatherProvider, WeatherSettings } from './api';
import type { FieldErrors } from './formRules';

export const KEY_PATTERN = /^[A-Za-z0-9_-]{8,128}$/;
export const KEY_HELP = 'A Pirate Weather key is 8 to 128 letters, digits, hyphens or underscores.';
export const KEY_FIELD = 'weather.pirate_weather_key';
export const PROVIDER_LABELS: Readonly<Record<WeatherProvider, string>> = {
  auto: 'Automatic: Pirate Weather with a key, otherwise Open-Meteo',
  'open-meteo': 'Open-Meteo only',
};

/** The key is never read back: leave it as stored, set a new one, or remove it. */
export type KeyEdit = { readonly kind: 'keep' } | { readonly kind: 'set'; readonly value: string } | { readonly kind: 'clear' };

export interface WeatherDraft {
  readonly provider: WeatherProvider;
  readonly keySet: boolean;
  readonly keyHint: string | null;
  readonly key: KeyEdit;
}

/** The server omits weather at its default (automatic, no key). */
export const weatherDraft = (w: WeatherSettings | undefined): WeatherDraft =>
  ({ provider: w?.provider ?? 'auto', keySet: w?.key_set ?? false, keyHint: w?.key_hint ?? null, key: { kind: 'keep' } });

export const keepKey = (d: WeatherDraft): WeatherDraft => ({ ...d, key: { kind: 'keep' } });
export const removeKey = (d: WeatherDraft): WeatherDraft => ({ ...d, key: { kind: 'clear' } });
export const replaceKey = (d: WeatherDraft, value: string): WeatherDraft =>
  ({ ...d, key: value.trim() === '' ? { kind: 'keep' } : { kind: 'set', value } });

/** What the key row says about the key: the saved one by its last characters, or the pending change. */
export function keyStatus(d: WeatherDraft): string | null {
  if (d.key.kind === 'clear') return 'Key will be removed on save';
  if (d.key.kind === 'set') return 'New key on save';
  return d.keySet ? 'Key set ••••' + (d.keyHint ?? '') : null;
}

export function validateWeather(d: WeatherDraft): FieldErrors {
  return d.key.kind === 'set' && !KEY_PATTERN.test(d.key.value.trim()) ? { [KEY_FIELD]: KEY_HELP } : {};
}

export interface WeatherPayload {
  readonly provider: WeatherProvider;
  readonly pirate_weather_key?: string;
}

export const weatherChanged = (draft: WeatherDraft, original: WeatherDraft): boolean =>
  draft.provider !== original.provider || draft.key.kind !== 'keep';

/** What to put in the settings' `weather`: undefined leaves it as saved. An absent key keeps the stored one. */
export function toWeatherPayload(draft: WeatherDraft, original: WeatherDraft): WeatherPayload | undefined {
  if (!weatherChanged(draft, original)) return undefined;
  if (draft.key.kind === 'set') return { provider: draft.provider, pirate_weather_key: draft.key.value.trim() };
  if (draft.key.kind === 'clear') return { provider: draft.provider, pirate_weather_key: '' };
  return { provider: draft.provider };
}

/** The result of the test call a new key gets on save: null when none was made. */
export function weatherCheckMessage(check: 'ok' | 'unverified' | undefined): string | null {
  if (check === 'ok') return 'Pirate Weather accepted the key: it works.';
  if (check === 'unverified') return 'Saved, but Pirate Weather couldn’t check the key just now. It is used once the service answers.';
  return null;
}
