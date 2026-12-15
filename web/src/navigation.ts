// In-app navigation: one decision for every hash change (nav links, in-page links, browser Back).
/** Where a hash points. `id` is a saved item's slug, or `new` for an unsaved one. */
export type SetupMode = 'first' | 'repair' | 'switch';
/** Add Apple TV: add one, re-pair a saved one (both codes), or pair its app list alone (Code 2). */
export type AppleTvMode = 'add' | 'repair' | 'companion';

export type AppLocation =
  | { readonly page: 'dashboard' | 'settings' | 'sources' | 'rules' | 'activities' }
  /** The dashboard with the setup gallery sheet open (`#/gallery`, for the README). */
  | { readonly page: 'gallery' }
  | { readonly page: 'source-crop' | 'rule'; readonly id: string }
  /** `appleTv`: a new Now Playing source for that Apple TV (from Add Apple TV's Done). */
  | { readonly page: 'source'; readonly id: string; readonly appleTv?: string }
  | { readonly page: 'apple-tv'; readonly mode: 'add' }
  | { readonly page: 'apple-tv'; readonly mode: 'repair' | 'companion'; readonly id: string }
  /** The receiver setup wizard: first run, re-pair the current receiver, or switch to another. */
  | { readonly page: 'setup'; readonly mode: SetupMode };

export const NEW_ID = 'new';
// The server's slug shape (director/rules.py SlugId); anything else can't name an item.
const SLUG = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const FIXED: Readonly<Record<string, AppLocation>> = {
  '': { page: 'dashboard' },
  settings: { page: 'settings' },
  crop: { page: 'sources' }, // the v2 crop page: each source owns its crop now
  sources: { page: 'sources' },
  rules: { page: 'rules' },
  activities: { page: 'activities' },
  gallery: { page: 'gallery' },
  setup: { page: 'setup', mode: 'first' },
};
const SETUP_MODES: readonly SetupMode[] = ['first', 'repair', 'switch'];
const ATV_PATHS: Readonly<Record<string, 'repair' | 'companion'>> = { repair: 'repair', 'app-list': 'companion' };
const ATV_PATH_OF: Readonly<Record<'repair' | 'companion', string>> = { repair: 'repair', companion: 'app-list' };

function parseAppleTv(rest: readonly string[]): AppLocation {
  const [id, tail, ...extra] = rest;
  if (id === 'add' && tail === undefined) return { page: 'apple-tv', mode: 'add' };
  const mode = tail === undefined ? undefined : ATV_PATHS[tail];
  return id !== undefined && SLUG.test(id) && mode && !extra.length ? { page: 'apple-tv', mode, id } : { page: 'settings' };
}

function parseItem(list: 'sources' | 'rules', rest: readonly string[]): AppLocation {
  const fallback: AppLocation = { page: list };
  const [id, tail, ...extra] = rest;
  const [device, ...more] = extra;
  if (list === 'sources' && id === NEW_ID && tail === 'apple-tv' && device && SLUG.test(device) && !more.length) {
    return { page: 'source', id, appleTv: device };
  }
  if (id === undefined || !SLUG.test(id) || extra.length) return fallback;
  if (tail === undefined) return { page: list === 'sources' ? 'source' : 'rule', id };
  // Cropping needs a saved source: snapshots are fetched by source id.
  if (list === 'sources' && tail === 'crop' && id !== NEW_ID) return { page: 'source-crop', id };
  return fallback;
}

export function parseHash(hash: string): AppLocation {
  const [head = '', ...rest] = hash.replace(/^#?\/?/, '').split('/');
  if (head === 'apple-tvs' && rest.length === 0) return { page: 'settings' };
  if (rest.length === 0) return FIXED[head] ?? { page: 'dashboard' };
  if (head === 'setup') {
    const mode = SETUP_MODES.find((m) => m === rest[0] && rest.length === 1);
    return { page: 'setup', mode: mode ?? 'first' };
  }
  if (head === 'apple-tvs') return parseAppleTv(rest);
  return head === 'sources' || head === 'rules' ? parseItem(head, rest) : { page: 'dashboard' };
}

export function hashFor(loc: AppLocation): string {
  switch (loc.page) {
    case 'dashboard': return '#/';
    case 'source': return loc.appleTv ? `#/sources/${loc.id}/apple-tv/${loc.appleTv}` : `#/sources/${loc.id}`;
    case 'apple-tv': return loc.mode === 'add' ? '#/apple-tvs/add' : `#/apple-tvs/${loc.id}/${ATV_PATH_OF[loc.mode]}`;
    case 'source-crop': return `#/sources/${loc.id}/crop`;
    case 'rule': return `#/rules/${loc.id}`;
    case 'setup': return loc.mode === 'first' ? '#/setup' : `#/setup/${loc.mode}`;
    default: return `#/${loc.page}`;
  }
}

export type NavigationDecision = 'commit' | 'block';

/** A change to another page, or another item on the same page, is blocked while there are unsaved edits. */
export function navigationDecision(dirty: boolean, currentHash: string, targetHash: string): NavigationDecision {
  const same = hashFor(parseHash(currentHash)) === hashFor(parseHash(targetHash));
  return dirty && !same ? 'block' : 'commit';
}

/** Spec "Unpaired state": while no receiver is set up, the dashboard sends you to the wizard. */
export function setupRedirect(hash: string, receiver: string | undefined): string | null {
  return receiver === 'unconfigured' && parseHash(hash).page === 'dashboard' ? '#/setup' : null;
}
