import { describe, expect, it } from 'vitest';
import type { HaPlayer, NowPlayingTrigger } from './api';
import {
  appOptions, backendOf, haAppsError, matchesNowHa, playerKeyOf, playerSummary, switchBackend, validPlayerId,
} from './haPlayerModel';

const KITCHEN = 'media_player.kitchen_speaker';
const PLAYER: HaPlayer = {
  entity_id: KITCHEN, name: 'Kitchen Speaker', status: 'connected', play_state: 'playing', title: 'Tidewater',
  artist: 'The Harbor Lights', app_id: 'ha.kitchen_speaker', app_name: 'Radio',
  apps: [{ bundle_id: 'com.spotify.client', name: 'Spotify' }, { bundle_id: 'Radio', name: 'Radio' }],
};
const ATV: NowPlayingTrigger = { type: 'now_playing', device_id: 'living-room', apps: ['com.netflix.Netflix'], hold_after_min: 5, max_min: 30 };
const HA: NowPlayingTrigger = { type: 'now_playing', entity_id: KITCHEN, apps: ['Radio'], hold_after_min: 5, max_min: null };

describe('the backend', () => {
  it('is HA when the entity is set, else the Apple TV', () => {
    expect(backendOf(ATV)).toBe('apple_tv');
    expect(backendOf(HA)).toBe('ha');
    expect(backendOf({ entity_id: '' })).toBe('ha');
    expect(playerKeyOf(ATV)).toBe('living-room');
    expect(playerKeyOf(HA)).toBe(KITCHEN);
  });

  it('switching clears the other key and the apps, and keeps the hold and cap', () => {
    const toHa = switchBackend(ATV, 'ha');
    expect(toHa).toEqual({ type: 'now_playing', entity_id: '', apps: [], hold_after_min: 5, max_min: 30 });
    expect('device_id' in toHa).toBe(false);
    const back = switchBackend(toHa, 'apple_tv');
    expect(back).toEqual({ type: 'now_playing', device_id: '', apps: [], hold_after_min: 5, max_min: 30 });
    expect('entity_id' in back).toBe(false);
    expect(switchBackend(HA, 'ha')).toBe(HA);
  });
});

describe('player ids', () => {
  const tooLong = `media_player.${'a'.repeat(243)}`;
  it.each([[KITCHEN, true], ['media_player.a1_b', true], ['light.x', false], ['media_player.X', false],
    ['media_player.', false], ['media_player.a/b', false], [tooLong, false]])('%s → %s', (id, ok) => {
    expect(validPlayerId(id)).toBe(ok);
  });
});

describe('matching now', () => {
  it('matches a titled player while it plays, by app id or app name', () => {
    expect(matchesNowHa([], PLAYER)).toBe(true);
    expect(matchesNowHa(['Radio'], PLAYER)).toBe(true);
    expect(matchesNowHa(['ha.kitchen_speaker'], PLAYER)).toBe(true);
    expect(matchesNowHa(['Spotify'], PLAYER)).toBe(false);
  });

  it('never matches paused, untitled, disconnected or unknown players', () => {
    expect(matchesNowHa([], { ...PLAYER, play_state: 'paused' })).toBe(false);
    expect(matchesNowHa([], { ...PLAYER, title: null })).toBe(false);
    expect(matchesNowHa([], { ...PLAYER, title: '  ' })).toBe(false);
    expect(matchesNowHa([], { ...PLAYER, status: 'connecting' })).toBe(false);
    expect(matchesNowHa([], null)).toBe(false);
  });

  it('summarises what the player is doing', () => {
    expect(playerSummary(PLAYER)).toEqual({ text: 'Playing · Radio', live: true });
    expect(playerSummary({ ...PLAYER, play_state: 'paused' })).toEqual({ text: 'Paused · Radio', live: false });
    expect(playerSummary({ ...PLAYER, play_state: 'idle' })).toEqual({ text: 'Nothing playing', live: false });
    expect(playerSummary({ ...PLAYER, status: 'connecting' })).toEqual({ text: 'Not available', live: false });
    expect(playerSummary(null)).toEqual({ text: 'Save to see it live', live: false });
  });
});

describe('apps', () => {
  it('offers the apps seen on the player, filtered by the search, with chosen ones kept', () => {
    expect(appOptions(PLAYER, [], '').map((a) => a.bundle_id)).toEqual(['com.spotify.client', 'Radio']);
    expect(appOptions(PLAYER, [], 'spot').map((a) => a.bundle_id)).toEqual(['com.spotify.client']);
    expect(appOptions(null, ['Plex'], '').map((a) => a.bundle_id)).toEqual(['Plex']);
  });

  it('mirrors the server: 1–64 printable characters each, unique, at most 50', () => {
    expect(haAppsError(['Spotify', 'com.spotify.client'])).toBeNull();
    expect(haAppsError(['Spotify', 'Spotify'])).toBe('Each app only once.');
    expect(haAppsError([''])).not.toBeNull();
    expect(haAppsError(['x'.repeat(65)])).not.toBeNull();
    expect(haAppsError(['a\nb'])).not.toBeNull();
    expect(haAppsError(Array.from({ length: 51 }, (_, i) => `App ${i}`))).not.toBeNull();
  });
});
