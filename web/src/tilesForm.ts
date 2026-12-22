// Map tiles form logic: the draft (URL, attribution and a write-only key edit), validation mirrored
// from director/map_tiles.py, "Add a map key" detection and the PUT payload.
import type { MapTiles } from './api';
import type { FieldErrors } from './formRules';

export const MAX_TEMPLATE_LENGTH = 2048;
export const MAX_ATTRIBUTION_LENGTH = 120;
export const MAX_KEY_LENGTH = 256;
export const KEY = '{key}';

const REQUIRED = ['{z}', '{x}', '{y}'];
const ALLOWED = new Set(['{z}', '{x}', '{y}', '{s}', '{r}', KEY]);
const SAMPLE: Readonly<Record<string, string>> = { '{z}': '0', '{x}': '0', '{y}': '0', '{s}': 'a', '{r}': '', [KEY]: 'k' };
const PLACEHOLDER = /\{[^{}]*\}/g;
const UNSAFE = /[\s\u0000-\u001f]/;
export const TEMPLATE_HELP = 'The tile URL needs {z}, {x} and {y}, for example https://tiles.example.org/{z}/{x}/{y}.png.';

/** The key is never read back: leave it as stored, set a new one, or clear it. */
export type KeyEdit = { readonly kind: 'keep' } | { readonly kind: 'set'; readonly value: string } | { readonly kind: 'clear' };

export interface TilesDraft {
  readonly url_template: string;
  readonly attribution: string;
  readonly keySet: boolean;
  readonly key: KeyEdit;
}

export interface TilesDefault { readonly url_template: string; readonly attribution: string }

export const emptyKeyEdit = (): KeyEdit => ({ kind: 'keep' });

export const tilesDraft = (t: MapTiles): TilesDraft =>
  ({ url_template: t.url_template, attribution: t.attribution, keySet: t.api_key_set ?? false, key: emptyKeyEdit() });

function templateError(raw: string): string | null {
  const t = raw.trim();
  if (t.length > MAX_TEMPLATE_LENGTH) return `Keep the tile URL to ${MAX_TEMPLATE_LENGTH} characters.`;
  if (UNSAFE.test(t)) return 'Use a single URL without spaces.';
  const unknown = (t.match(PLACEHOLDER) ?? []).find((p) => !ALLOWED.has(p));
  if (unknown) return `${unknown} isn’t a placeholder the director knows. Use {z}, {x}, {y}, {s}, {r} or {key}.`;
  if (!REQUIRED.every((p) => t.includes(p))) return TEMPLATE_HELP;
  try {
    const url = new URL(t.replace(PLACEHOLDER, (p) => SAMPLE[p] ?? ''));
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return 'Use an http or https URL.';
    return url.hostname ? null : 'The tile URL needs a host.';
  } catch {
    return 'Use a valid http or https URL.';
  }
}

export function validateTiles(d: TilesDraft): FieldErrors {
  const out: Record<string, string> = {};
  const template = templateError(d.url_template);
  if (template) out['map_tiles.url_template'] = template;
  const attribution = d.attribution.trim();
  if (attribution.length > MAX_ATTRIBUTION_LENGTH) out['map_tiles.attribution'] = `Keep the attribution to ${MAX_ATTRIBUTION_LENGTH} characters.`;
  else if (/[\u0000-\u001f]/.test(attribution)) out['map_tiles.attribution'] = 'Keep the attribution to one line.';
  if (d.key.kind === 'set') {
    const key = d.key.value.trim();
    if (key.length > MAX_KEY_LENGTH || UNSAFE.test(key)) out['map_tiles.api_key'] = `Paste the key as one word, up to ${MAX_KEY_LENGTH} characters.`;
  }
  return out;
}

export const isDefaultTiles = (d: TilesDraft, def: TilesDefault): boolean =>
  d.url_template.trim() === def.url_template && d.attribution.trim() === def.attribution;

/** A {key} template with no key from settings (stored or being typed) or the config file: cards draw no map. */
export function mapKeyMissing(d: TilesDraft, keyFromEnv: boolean): boolean {
  if (!d.url_template.includes(KEY) || keyFromEnv) return false;
  if (d.key.kind === 'set') return d.key.value.trim() === '';
  return d.key.kind === 'clear' || !d.keySet;
}

export function toTilesPayload(d: TilesDraft): MapTiles {
  const base = { url_template: d.url_template.trim(), attribution: d.attribution.trim() };
  if (d.key.kind === 'set' && d.key.value.trim()) return { ...base, api_key: d.key.value.trim() };
  if (d.key.kind === 'clear') return { ...base, api_key: '' };
  return base;
}
