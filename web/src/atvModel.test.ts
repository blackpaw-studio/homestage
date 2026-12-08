import { describe, expect, it } from 'vitest';
import type { AppleTv, AtvPlaying } from './api';
import { dashboardLines, matchesNow, metaLine, nowLine, playingSummary, removeNote, statusOf } from './atvModel';

const SEVERANCE: AtvPlaying = {
  play_state: 'playing', app_id: 'com.apple.TVWatchList', app_name: 'Apple TV+', title: 'Woe’s Hollow',
  series: 'Severance', season: 2, episode: 7, artist: null, has_artwork: true,
};
const LIVING: AppleTv = {
  id: 'living-room', name: 'Living Room Apple TV', model: 'Apple TV 4K', address: '192.168.1.31',
  paired: { airplay: true, companion: true }, status: 'connected', retry_in_s: null, now_playing: SEVERANCE,
  recent_apps: [], used_by: { sources: ['Now Playing'], rules: ['TV time'] },
};
const plain = (parts: readonly { text: string }[]) => parts.map((p) => p.text).join('');
const bold = (parts: readonly { text: string; bold?: boolean }[]) => parts.filter((p) => p.bold).map((p) => p.text);
const playing = (over: Partial<AtvPlaying>): AppleTv => ({ ...LIVING, now_playing: { ...SEVERANCE, ...over } });

describe('status', () => {
  it('reads each link state', () => {
    expect(statusOf(LIVING)).toEqual({ label: 'Connected', tone: 'ok' });
    expect(statusOf({ ...LIVING, status: 'connecting' })).toEqual({ label: 'Connecting…', tone: 'busy' });
    expect(statusOf({ ...LIVING, status: 'needs_repair' })).toEqual({ label: 'Needs re-pair', tone: 'error' });
  });
});

describe('what’s playing', () => {
  it('names the series for TV, in gold, with the artwork chip when there is art', () => {
    const line = nowLine(LIVING);
    expect(line).toMatchObject({ tone: 'live', art: true });
    expect(plain(line.parts)).toBe('Playing Severance · Apple TV+');
    expect(bold(line.parts)).toEqual(['Severance']);
  });

  it('names the title for music and films, and drops the art chip when asked or absent', () => {
    expect(plain(nowLine(playing({ series: null, title: 'Blue in Green', has_artwork: false })).parts))
      .toBe('Playing Blue in Green · Apple TV+');
    expect(nowLine(LIVING, { art: false }).art).toBe(false);
    expect(nowLine(playing({ has_artwork: false })).art).toBe(false);
  });

  it('counts seeking and loading as playing, like the card', () => {
    expect(nowLine(playing({ play_state: 'seeking' })).tone).toBe('live');
    expect(nowLine(playing({ play_state: 'loading' })).tone).toBe('live');
  });

  it('reads paused without gold', () => {
    const line = nowLine(playing({ play_state: 'paused' }));
    expect(line.tone).toBe('plain');
    expect(plain(line.parts)).toBe('Paused Severance · Apple TV+');
  });

  it('falls back to the app when nothing names the item, and to the app id without a name', () => {
    expect(plain(nowLine(playing({ series: null, title: null, app_name: 'Orpheus+' })).parts)).toBe('Playing in Orpheus+');
    expect(plain(nowLine(playing({ app_name: null })).parts)).toBe('Playing Severance · com.apple.TVWatchList');
    expect(plain(nowLine(playing({ series: null, title: null, app_name: null, app_id: null })).parts)).toBe('Playing');
  });

  it('is quiet when nothing plays, and says why when it can’t see', () => {
    expect(nowLine({ ...LIVING, now_playing: null })).toMatchObject({ tone: 'quiet', parts: [{ text: 'Nothing playing' }] });
    expect(plain(nowLine(playing({ play_state: 'idle' })).parts)).toBe('Nothing playing');
    expect(plain(nowLine({ ...LIVING, status: 'connecting', retry_in_s: 32, now_playing: null }).parts))
      .toBe('Asleep or unreachable · Retrying in 32 s');
    expect(plain(nowLine({ ...LIVING, status: 'connecting', now_playing: null }).parts)).toBe('Connecting…');
    expect(nowLine({ ...LIVING, status: 'needs_repair', now_playing: null })).toMatchObject({
      tone: 'error', parts: [{ text: 'The Apple TV turned down the saved pairing.' }],
    });
  });

  it('summarizes for the rule editor’s facts', () => {
    expect(playingSummary(LIVING)).toEqual({ text: 'Playing · Apple TV+', live: true });
    expect(playingSummary(playing({ play_state: 'paused' }))).toEqual({ text: 'Paused · Apple TV+', live: false });
    expect(playingSummary({ ...LIVING, now_playing: null })).toEqual({ text: 'Nothing playing', live: false });
    expect(playingSummary({ ...LIVING, status: 'needs_repair' })).toEqual({ text: 'Needs re-pair', live: false });
  });
});

describe('whether a trigger matches now', () => {
  const any = { apps: [] as string[] };
  it('matches while it plays, seeks or loads, like the director; paused and asleep don’t', () => {
    expect(matchesNow(any, LIVING)).toBe(true);
    expect(matchesNow(any, playing({ play_state: 'seeking' }))).toBe(true);
    expect(matchesNow(any, playing({ play_state: 'loading' }))).toBe(true);
    expect(matchesNow(any, playing({ play_state: 'paused' }))).toBe(false);
    expect(matchesNow(any, { ...LIVING, status: 'connecting' })).toBe(false);
    expect(matchesNow(any, { ...LIVING, now_playing: null })).toBe(false);
    expect(matchesNow(any, null)).toBe(false);
  });

  it('needs one of the chosen apps when there are any', () => {
    expect(matchesNow({ apps: ['com.apple.TVWatchList'] }, LIVING)).toBe(true);
    expect(matchesNow({ apps: ['com.plexapp.plex'] }, LIVING)).toBe(false);
    expect(matchesNow({ apps: ['com.plexapp.plex'] }, playing({ app_id: null }))).toBe(false);
  });
});

describe('the Settings row', () => {
  it('lists model, address and how many things use it; flags a missing app list', () => {
    expect(metaLine(LIVING)).toEqual({ text: 'Apple TV 4K · 192.168.1.31 · Used by 2', appListMissing: false });
    const bare = { ...LIVING, model: null, used_by: { sources: [], rules: [] }, paired: { airplay: true, companion: false } };
    expect(metaLine(bare)).toEqual({ text: '192.168.1.31', appListMissing: true });
  });

  it('names what blocks removal before any DELETE', () => {
    const note = removeNote(LIVING);
    expect(note).toMatchObject({ blocked: true, title: 'Living Room Apple TV is in use' });
    expect(plain(note.parts)).toBe(
      'The source Now Playing and the rule TV time use it. Change them to another Apple TV or delete them, then remove it.',
    );
    expect(bold(note.parts)).toEqual(['Now Playing', 'TV time']);
    const many = removeNote({ ...LIVING, used_by: { sources: ['A', 'B', 'C'], rules: [] } });
    expect(plain(many.parts)).toMatch(/^The sources A, B and C use it\./);
  });

  it('confirms a free removal', () => {
    const note = removeNote({ ...LIVING, name: 'Bedroom Apple TV', used_by: { sources: [], rules: [] } });
    expect(note).toMatchObject({ blocked: false, title: 'Remove Bedroom Apple TV?' });
    expect(plain(note.parts)).toBe('Its pairing is deleted. To add it back you’d type both codes again. Nothing uses it.');
  });
});

describe('the Dashboard', () => {
  it('has no Apple TV line without devices, and an unlabelled line for one', () => {
    expect(dashboardLines([])).toEqual({ key: null, lines: [] });
    const one = dashboardLines([LIVING]);
    expect(one.key).toBe('Apple TV');
    expect(one.lines).toHaveLength(1);
    expect(one.lines[0]).toMatchObject({ label: null, repair: false });
    expect(plain(one.lines[0]!.line.parts)).toBe('Playing Severance · Apple TV+');
    expect(one.lines[0]!.line.art).toBe(false);
  });

  it('labels each device when there are several, linking a re-pair to Settings', () => {
    const office = { ...LIVING, id: 'office', name: 'Office', status: 'needs_repair' as const, now_playing: null };
    const view = dashboardLines([LIVING, office]);
    expect(view.key).toBe('Apple TVs');
    expect(view.lines.map((l) => l.label)).toEqual(['Living Room Apple TV', 'Office']);
    expect(view.lines[1]).toMatchObject({ repair: true });
    expect(plain(view.lines[1]!.line.parts)).toBe('Needs re-pair');
  });
});
