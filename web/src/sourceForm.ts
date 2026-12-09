// Pure source-form logic: the draft, validation mirrored from director/settings.py, and 422 mapping.
// The draft carries every kind's parts, so switching Stream ↔ Card ↔ Now Playing never loses what
// was typed; only the chosen kind's parts are sent.
import type { Card, CropSquare, Source, SourceKind } from './api';
import { emptyCard, toCardPayload, validateCard } from './cardForm';
import { nameError, scopedErrors, type FieldErrors } from './formRules';
import { backendOf, validPlayerId, type Backend } from './haPlayerModel';

export interface SourceDraft {
  readonly id: string | null;
  readonly name: string;
  readonly kind: SourceKind;
  readonly url: string;
  readonly crop: CropSquare | null;
  readonly card: Card;
  /** Which player a Now Playing source draws: an Apple TV or an HA media player. */
  readonly npBackend: Backend;
  /** The Apple TV a Now Playing source draws; '' until one is picked. */
  readonly deviceId: string;
  /** The HA media player a Now Playing source draws; '' until one is picked. */
  readonly entityId: string;
}

export const MAX_SOURCES = 20;
export const MAX_URL_LENGTH = 2048;
export const URL_SCHEMES: readonly string[] = ['http:', 'https:', 'rtsp:', 'rtsps:'];

export const emptySource = (): SourceDraft =>
  ({ id: null, name: '', kind: 'stream', url: '', crop: null, card: emptyCard(), npBackend: 'apple_tv', deviceId: '', entityId: '' });

export function toDraft(s: Source): SourceDraft {
  const base = { ...emptySource(), id: s.id, name: s.name };
  switch (s.kind) {
    case 'card': return { ...base, kind: 'card', card: s.card };
    case 'now_playing': return {
      ...base, kind: 'now_playing', npBackend: backendOf(s.now_playing),
      deviceId: s.now_playing.device_id ?? '', entityId: s.now_playing.entity_id ?? '',
    };
    case 'stream': return { ...base, kind: 'stream', url: s.url, crop: s.crop };
  }
}

export const setKind = (d: SourceDraft, kind: SourceKind): SourceDraft => ({ ...d, kind });

// Whitespace or control characters anywhere, as the server refuses them.
const UNSAFE_CHARS = /[\s\u0000-\u001f]/;

function urlError(url: string): string | null {
  if (!url) return 'Enter the stream URL.';
  if (url.length > MAX_URL_LENGTH || UNSAFE_CHARS.test(url)) return 'Use a single http(s) or rtsp(s) URL.';
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return 'Use a valid http(s) or rtsp(s) URL.';
  }
  if (!URL_SCHEMES.includes(parsed.protocol)) return 'Use an http(s) or rtsp(s) URL.';
  return parsed.hostname ? null : 'The URL needs a host.';
}

/** 4:2:0 chroma needs even offsets and an even, positive side. */
function cropErrors(crop: CropSquare): Record<string, string> {
  const errors: Record<string, string> = {};
  for (const key of ['x', 'y'] as const) {
    const v = crop[key];
    if (!Number.isInteger(v) || v < 0) errors[`crop.${key}`] = 'Must be a whole number, not negative.';
    else if (v % 2) errors[`crop.${key}`] = 'Must be even.';
  }
  if (!Number.isInteger(crop.size) || crop.size <= 0) errors['crop.size'] = 'Must be a positive whole number.';
  else if (crop.size % 2) errors['crop.size'] = 'Must be even.';
  return errors;
}

/** Keys are `name`, then `url` and `crop.x|y|size` for a stream, `card.*` for a card or
 * `now_playing.device_id` or `now_playing.entity_id` for Now Playing. Frame fit and the device's existence are checked by the
 * server. Empty means valid. */
export function validateSource(s: SourceDraft): FieldErrors {
  const errors: Record<string, string> = {};
  const name = nameError(s.name);
  if (name) errors.name = name;
  if (s.kind === 'card') return { ...errors, ...validateCard(s.card) };
  if (s.kind === 'now_playing') {
    if (s.npBackend === 'ha') {
      return validPlayerId(s.entityId) ? errors : { ...errors, 'now_playing.entity_id': 'Pick a media player.' };
    }
    return s.deviceId ? errors : { ...errors, 'now_playing.device_id': 'Pick an Apple TV.' };
  }
  const url = urlError(s.url.trim());
  if (url) errors.url = url;
  return s.crop ? { ...errors, ...cropErrors(s.crop) } : errors;
}

export const validateSourceList = (sources: readonly unknown[]): FieldErrors =>
  sources.length > MAX_SOURCES ? { sources: `Up to ${MAX_SOURCES} sources.` } : {};

export const sourceErrorsFromServer = (fields: FieldErrors, index: number): FieldErrors =>
  scopedErrors(fields, 'sources', index);

export function toSourcePayload(s: SourceDraft): Source {
  const base = { id: s.id, name: s.name.trim() };
  switch (s.kind) {
    case 'card': return { ...base, kind: 'card', card: toCardPayload(s.card) };
    case 'now_playing': return {
      ...base, kind: 'now_playing',
      now_playing: s.npBackend === 'ha' ? { entity_id: s.entityId } : { device_id: s.deviceId },
    };
    case 'stream': return { ...base, kind: 'stream', url: s.url.trim(), crop: s.crop };
  }
}

/** HLS for http(s), RTSP for rtsp(s); never the path or query (they can hold tokens). */
export function streamKind(url: string): { readonly kind: string; readonly host: string } | null {
  try {
    const u = new URL(url);
    const kind = u.protocol.startsWith('rtsp') ? 'RTSP' : u.protocol.startsWith('http') ? 'HLS' : null;
    return kind && u.host ? { kind, host: u.host } : null;
  } catch {
    return null;
  }
}
