// Pure source-form logic: the draft, validation mirrored from director/settings.py, and 422 mapping.
// The draft carries every kind's parts, so switching Stream ↔ Card ↔ Now Playing never loses what
// was typed; only the chosen kind's parts are sent.
import type { Card, CropSquare, Source, SourceKind } from './api';
import { cropFieldErrors } from './crop/math';
import { emptyCard, setLayout, toCardPayload, validateCard } from './cardForm';
import { nameError, scopedErrors, type FieldErrors } from './formRules';
import { backendOf, validPlayerId, type Backend } from './haPlayerModel';

export interface SourceDraft {
  readonly id: string | null;
  readonly name: string;
  readonly kind: SourceKind;
  /** Whether the shared header draws the clock; every kind has it. */
  readonly clock: boolean;
  /** Which edge of a stream's video the header sits on; only a stream without an overlay sends it. */
  readonly headerPosition: HeaderPosition;
  /** Where a stream's video comes from; the draft keeps both, only the chosen one is sent. */
  readonly video: StreamVideo;
  readonly url: string;
  readonly cameraEntity: string;
  readonly crop: CropSquare | null;
  /** Whether a stream carries its overlay card; the card is kept in the draft while it is off. */
  readonly overlayOn: boolean;
  /** The overlay: always a progress card, never with a picture (the video is its picture). */
  readonly overlay: Card;
  readonly card: Card;
  /** Which player a Now Playing source draws: an Apple TV or an HA media player. */
  readonly npBackend: Backend;
  /** The Apple TV a Now Playing source draws; '' until one is picked. */
  readonly deviceId: string;
  /** The HA media player a Now Playing source draws; '' until one is picked. */
  readonly entityId: string;
}

export type StreamVideo = 'url' | 'camera';
export type HeaderPosition = 'top' | 'bottom';

export const MAX_SOURCES = 20;
export const CAMERA_ENTITY = /^camera\.[a-z0-9_]+$/;

const emptyOverlay = (): Card => setLayout(emptyCard(), 'progress');
export const MAX_URL_LENGTH = 2048;
export const URL_SCHEMES: readonly string[] = ['http:', 'https:', 'rtsp:', 'rtsps:'];

export const emptySource = (): SourceDraft =>
  ({
    id: null, name: '', kind: 'stream', clock: true, headerPosition: 'top', video: 'url', url: '', cameraEntity: '', crop: null, overlayOn: false,
    overlay: emptyOverlay(), card: emptyCard(), npBackend: 'apple_tv', deviceId: '', entityId: '',
  });

export function toDraft(s: Source): SourceDraft {
  const base = { ...emptySource(), id: s.id, name: s.name, clock: s.clock ?? true };
  switch (s.kind) {
    case 'card': return { ...base, kind: 'card', card: s.card };
    case 'now_playing': return {
      ...base, kind: 'now_playing', npBackend: backendOf(s.now_playing),
      deviceId: s.now_playing.device_id ?? '', entityId: s.now_playing.entity_id ?? '',
    };
    case 'stream': return {
      ...base, kind: 'stream', video: s.camera_entity ? 'camera' : 'url', url: s.url ?? '', cameraEntity: s.camera_entity ?? '',
      headerPosition: s.header_position ?? 'top', crop: s.crop, overlayOn: Boolean(s.overlay), overlay: s.overlay ? s.overlay.card : emptyOverlay(),
    };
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
  if (s.video === 'camera') {
    if (!CAMERA_ENTITY.test(s.cameraEntity)) errors.camera_entity = 'Pick a camera entity.';
  } else {
    const url = urlError(s.url.trim());
    if (url) errors.url = url;
  }
  const overlay = s.overlayOn ? scopeKeys(validateCard(overlayCard(s.overlay)), 'overlay.') : {};
  return { ...errors, ...overlay, ...(s.crop ? cropFieldErrors(s.crop, 'crop') : {}) };
}

/** The overlay as the server takes it: a progress card with no picture. */
const overlayCard = (card: Card): Card => ({ ...setLayout(card, 'progress'), image_entity: null, image_crop: null });

const scopeKeys = (errors: FieldErrors, prefix: string): FieldErrors =>
  Object.fromEntries(Object.entries(errors).map(([k, v]) => [`${prefix}${k}`, v]));

export const validateSourceList = (sources: readonly unknown[]): FieldErrors =>
  sources.length > MAX_SOURCES ? { sources: `Up to ${MAX_SOURCES} sources.` } : {};

export const sourceErrorsFromServer = (fields: FieldErrors, index: number): FieldErrors =>
  scopedErrors(fields, 'sources', index);

export function toSourcePayload(s: SourceDraft): Source {
  const base = { id: s.id, name: s.name.trim(), clock: s.clock };
  switch (s.kind) {
    case 'card': return { ...base, kind: 'card', card: toCardPayload(s.card) };
    case 'now_playing': return {
      ...base, kind: 'now_playing',
      now_playing: s.npBackend === 'ha' ? { entity_id: s.entityId } : { device_id: s.deviceId },
    };
    case 'stream': return {
      ...base, kind: 'stream',
      ...(s.video === 'camera' ? { camera_entity: s.cameraEntity } : { url: s.url.trim() }),
      crop: s.crop,
      ...(s.headerPosition === 'bottom' && !s.overlayOn ? { header_position: 'bottom' as const } : {}),
      ...(s.overlayOn ? { overlay: { card: toCardPayload(overlayCard(s.overlay)) } } : {}),
    };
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
