// Pure logic for Now Playing from a Home Assistant media player: which backend a source or trigger
// uses, switching between them, the live-match fact, the apps a rule can pick, and validation
// mirrored from director/rules.py (MediaPlayerId, AppKey) and evaluator.now_playing_matches.
import type { AtvApp, HaPlayer, NowPlayingTrigger, PlayerKey } from './api';

export type Backend = 'apple_tv' | 'ha';

export const BACKENDS: ReadonlyArray<readonly [Backend, string]> = [['apple_tv', 'Apple TV'], ['ha', 'Home Assistant media player']];
export const MEDIA_PLAYER_DOMAIN = 'media_player';
export const MAX_TRIGGER_APPS = 50;
const MEDIA_PLAYER_ID = /^media_player\.[a-z0-9_]{1,242}$/;
const APP_KEY = /^[^\u0000-\u001f\u007f]{1,64}$/;
const PLAYING = new Set(['playing', 'seeking', 'loading']);

type KeyLike = { readonly device_id?: string; readonly entity_id?: string };

export const backendOf = (k: KeyLike): Backend => (k.entity_id !== undefined ? 'ha' : 'apple_tv');

/** The player's id: the Apple TV slug or the HA entity id ('' while unpicked). */
export const playerKeyOf = (k: KeyLike): string => k.device_id ?? k.entity_id ?? '';

export const validPlayerId = (id: string): boolean => MEDIA_PLAYER_ID.test(id);

/** The key of a fresh pick on `backend`. */
export const emptyKey = (backend: Backend): PlayerKey => (backend === 'ha' ? { entity_id: '' } : { device_id: '' });

/** The trigger on the other backend: its key emptied and its apps cleared (they don't carry over). */
export function switchBackend(t: NowPlayingTrigger, backend: Backend): NowPlayingTrigger {
  if (backendOf(t) === backend) return t;
  return { type: 'now_playing', ...emptyKey(backend), apps: [], hold_after_min: t.hold_after_min, max_min: t.max_min };
}

/** The director's match for an HA player: connected, playing (or seeking or loading) with a title,
 * in one of the chosen apps by app id or app name, or any app when none are chosen. */
export function matchesNowHa(apps: readonly string[], p: HaPlayer | null): boolean {
  if (!p || p.status !== 'connected' || !PLAYING.has(p.play_state) || !p.title?.trim()) return false;
  if (apps.length === 0) return true;
  return (p.app_id !== null && apps.includes(p.app_id)) || (p.app_name !== null && apps.includes(p.app_name));
}

/** "Playing · Radio", "Paused · Radio", "Nothing playing", or why it isn't known. */
export function playerSummary(p: HaPlayer | null): { readonly text: string; readonly live: boolean } {
  if (!p) return { text: 'Save to see it live', live: false };
  if (p.status !== 'connected') return { text: 'Not available', live: false };
  const titled = !!p.title?.trim();
  const app = p.app_name ? ` · ${p.app_name}` : '';
  if (titled && PLAYING.has(p.play_state)) return { text: `Playing${app}`, live: true };
  if (titled && p.play_state === 'paused') return { text: `Paused${app}`, live: false };
  return { text: 'Nothing playing', live: false };
}

/** The apps to offer: those seen on the player, then chosen ones it hasn't reported (since a
 * restart), matching the search by name or value. */
export function appOptions(p: HaPlayer | null, chosen: readonly string[], q: string): readonly AtvApp[] {
  const seen = p?.apps ?? [];
  const extra = chosen.filter((c) => !seen.some((a) => a.bundle_id === c)).map((c) => ({ bundle_id: c, name: c }));
  const needle = q.trim().toLowerCase();
  return [...seen, ...extra].filter((a) => !needle || a.name.toLowerCase().includes(needle) || a.bundle_id.toLowerCase().includes(needle));
}

export function haAppsError(apps: readonly string[]): string | null {
  if (apps.length > MAX_TRIGGER_APPS) return `Up to ${MAX_TRIGGER_APPS} apps.`;
  if (new Set(apps).size !== apps.length) return 'Each app only once.';
  return apps.every((a) => APP_KEY.test(a)) ? null : 'An app name must be 1 to 64 characters.';
}
