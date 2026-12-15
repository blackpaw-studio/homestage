// The settings and inputs the gallery's tests and its Python fixture build every recipe against. Documentation-only
// values (RFC 5737 addresses), since the fixture is committed to a public repo.
import type { PlayerKey, RulesSettings, Source } from './api';
import type { GalleryInputs } from './gallery';

export const CAMERA: Source = { id: 'camera', name: 'Camera', kind: 'stream', url: 'rtsp://198.51.100.5/stream', crop: null };
export const NOW_PLAYING_SOURCE: Source = { id: 'now-playing', name: 'Now Playing', kind: 'now_playing', now_playing: { device_id: 'bedroom' } };

export const BASE: RulesSettings = {
  enabled: true,
  retry_count: 3,
  sources: [CAMERA],
  rules: [],
  map_tiles: { url_template: 'https://tiles.example.invalid/{z}/{x}/{y}.png', attribution: 'Example' },
  icon_storefront: 'us',
};

export const LIVING_ROOM: PlayerKey = { device_id: 'living-room' };
export const KITCHEN_SPEAKER: PlayerKey = { entity_id: 'media_player.kitchen_speaker' };

export const INPUTS: GalleryInputs = {
  team: { league: 'nba', id: '18', name: 'New York Knicks' },
  player: LIVING_ROOM,
  source: 'camera',
  start: '07:00',
  end: '09:00',
};

/** Freezes `value` and everything in it, so a recipe that mutates its input throws instead of passing. */
export function deepFreeze<T>(value: T): T {
  if (value !== null && typeof value === 'object' && !Object.isFrozen(value)) {
    Object.values(value).forEach(deepFreeze);
    Object.freeze(value);
  }
  return value;
}
