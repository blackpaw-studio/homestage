import { describe, expect, it } from 'vitest';
import { hashFor, navigationDecision, parseHash, setupRedirect } from './navigation';

describe('navigationDecision', () => {
  it('blocks leaving a page with unsaved edits, whichever way the hash changed', () => {
    expect(navigationDecision(true, '#/settings', '#/crop')).toBe('block');
    expect(navigationDecision(true, '#/crop', '#/')).toBe('block');
    expect(navigationDecision(true, '#/settings', '')).toBe('block');
  });

  it('lets a clean page navigate and a dirty page stay put', () => {
    expect(navigationDecision(false, '#/settings', '#/crop')).toBe('commit');
    expect(navigationDecision(true, '#/settings', '#/settings')).toBe('commit');
  });

  it('treats unknown hashes as the dashboard', () => {
    expect(parseHash('#/nope')).toEqual({ page: 'dashboard' });
    expect(parseHash('')).toEqual({ page: 'dashboard' });
  });
});

describe('gallery route', () => {
  it('opens the dashboard with the gallery sheet, and round-trips', () => {
    expect(parseHash('#/gallery')).toEqual({ page: 'gallery' });
    expect(hashFor({ page: 'gallery' })).toBe('#/gallery');
    expect(parseHash('#/gallery/extra')).toEqual({ page: 'dashboard' });
  });
});

describe('param routes (v3)', () => {
  it('parses the source and rule routes, including new', () => {
    expect(parseHash('#/sources')).toEqual({ page: 'sources' });
    expect(parseHash('#/sources/camera')).toEqual({ page: 'source', id: 'camera' });
    expect(parseHash('#/sources/new')).toEqual({ page: 'source', id: 'new' });
    expect(parseHash('#/sources/camera/crop')).toEqual({ page: 'source-crop', id: 'camera' });
    expect(parseHash('#/rules')).toEqual({ page: 'rules' });
    expect(parseHash('#/rules/golden-hour')).toEqual({ page: 'rule', id: 'golden-hour' });
    expect(parseHash('#/rules/new')).toEqual({ page: 'rule', id: 'new' });
  });

  it('has one Activities page, with no item routes', () => {
    expect(parseHash('#/activities')).toEqual({ page: 'activities' });
    expect(parseHash('#/activities/anything')).toEqual({ page: 'dashboard' });
    expect(hashFor({ page: 'activities' })).toBe('#/activities');
  });

  it('keeps Settings, sends the old crop page to Sources, and sends unknown hashes to the dashboard', () => {
    expect(parseHash('#/settings')).toEqual({ page: 'settings' });
    expect(parseHash('#/crop')).toEqual({ page: 'sources' }); // old v2 bookmark
    expect(parseHash('')).toEqual({ page: 'dashboard' });
    expect(parseHash('#/nope/x')).toEqual({ page: 'dashboard' });
  });

  it('falls back to the list for an id that can’t be a slug, and for cropping an unsaved source', () => {
    expect(parseHash('#/sources/Bad%20Id')).toEqual({ page: 'sources' });
    expect(parseHash('#/rules/a/b')).toEqual({ page: 'rules' });
    expect(parseHash('#/sources/new/crop')).toEqual({ page: 'sources' });
  });

  it('round-trips through hashFor', () => {
    for (const hash of ['#/', '#/sources', '#/sources/sky', '#/sources/sky/crop', '#/rules', '#/rules/new', '#/settings']) {
      expect(hashFor(parseHash(hash))).toBe(hash);
    }
  });

  it('blocks a dirty editor from switching to another item on the same page', () => {
    expect(navigationDecision(true, '#/rules/a', '#/rules/b')).toBe('block');
    expect(navigationDecision(true, '#/sources/a', '#/sources/a/crop')).toBe('block');
    expect(navigationDecision(true, '#/rules/a', '#/rules/a')).toBe('commit');
    expect(navigationDecision(false, '#/rules/a', '#/rules/b')).toBe('commit');
  });
});

describe('setup wizard routes', () => {
  it('parses the wizard and its re-pair and switch entries', () => {
    expect(parseHash('#/setup')).toEqual({ page: 'setup', mode: 'first' });
    expect(parseHash('#/setup/repair')).toEqual({ page: 'setup', mode: 'repair' });
    expect(parseHash('#/setup/switch')).toEqual({ page: 'setup', mode: 'switch' });
    expect(parseHash('#/setup/nope')).toEqual({ page: 'setup', mode: 'first' });
    expect(hashFor({ page: 'setup', mode: 'first' })).toBe('#/setup');
    expect(hashFor({ page: 'setup', mode: 'repair' })).toBe('#/setup/repair');
  });

  it('sends the dashboard to the wizard only while no receiver is set up', () => {
    expect(setupRedirect('#/', 'unconfigured')).toBe('#/setup');
    expect(setupRedirect('', 'unconfigured')).toBe('#/setup');
    expect(setupRedirect('#/settings', 'unconfigured')).toBeNull(); // "Set up later" goes here
    expect(setupRedirect('#/rules', 'unconfigured')).toBeNull();
    expect(setupRedirect('#/', 'ready')).toBeNull();
    expect(setupRedirect('#/', 'halted')).toBeNull();
    expect(setupRedirect('#/', 'setup')).toBeNull();
    expect(setupRedirect('#/', undefined)).toBeNull(); // status not loaded yet
  });
});

describe('Apple TV routes', () => {
  it('opens Add Apple TV, re-pair and the app list alone for a saved one', () => {
    expect(parseHash('#/apple-tvs/add')).toEqual({ page: 'apple-tv', mode: 'add' });
    expect(parseHash('#/apple-tvs/living-room/repair')).toEqual({ page: 'apple-tv', mode: 'repair', id: 'living-room' });
    expect(parseHash('#/apple-tvs/living-room/app-list')).toEqual({ page: 'apple-tv', mode: 'companion', id: 'living-room' });
  });

  it('sends anything else under Apple TVs to Settings', () => {
    for (const hash of ['#/apple-tvs', '#/apple-tvs/Bad%20Id/repair', '#/apple-tvs/den/nope', '#/apple-tvs/add/x']) {
      expect(parseHash(hash)).toEqual({ page: 'settings' });
    }
  });

  it('opens a new Now Playing source for an Apple TV', () => {
    expect(parseHash('#/sources/new/apple-tv/living-room')).toEqual({ page: 'source', id: 'new', appleTv: 'living-room' });
    expect(parseHash('#/sources/camera/apple-tv/den')).toEqual({ page: 'sources' });
  });

  it('round-trips through hashFor', () => {
    for (const hash of ['#/apple-tvs/add', '#/apple-tvs/den/repair', '#/apple-tvs/den/app-list', '#/sources/new/apple-tv/den']) {
      expect(hashFor(parseHash(hash))).toBe(hash);
    }
  });
});
