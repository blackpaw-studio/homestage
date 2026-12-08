// What the UI says about a paired Apple TV: its link status, what it's playing, its Settings row
// and the Dashboard lines. Pure; built from
// GET /api/apple-tvs.
import type { AppleTv, AtvPlaying } from './api';
import type { TextPart } from './ruleText';

export type StatusTone = 'ok' | 'busy' | 'error';
export interface AtvStatusView { readonly label: string; readonly tone: StatusTone }

/** live: gold, something plays; plain: paused; quiet: nothing to show; error: it can't see. */
export type LineTone = 'live' | 'plain' | 'quiet' | 'error';
export interface NowLineView {
  readonly tone: LineTone;
  readonly parts: readonly TextPart[];
  /** Lead with the 36 × 20 artwork chip. */
  readonly art: boolean;
}

const t = (text: string): TextPart => ({ text });
const b = (text: string): TextPart => ({ text, bold: true });

// The card's mapping: seeking and loading keep showing as playing (np_layout SHOWN).
const PLAYING = new Set(['playing', 'seeking', 'loading']);

const STATUS: Readonly<Record<AppleTv['status'], AtvStatusView>> = {
  connected: { label: 'Connected', tone: 'ok' },
  connecting: { label: 'Connecting…', tone: 'busy' },
  needs_repair: { label: 'Needs re-pair', tone: 'error' },
};

export const statusOf = (atv: AppleTv): AtvStatusView => STATUS[atv.status];

/** Playing or paused media, or null when nothing worth naming plays. */
function shown(atv: AppleTv): { readonly np: AtvPlaying; readonly paused: boolean } | null {
  const np = atv.status === 'connected' ? atv.now_playing : null;
  if (!np) return null;
  if (PLAYING.has(np.play_state)) return { np, paused: false };
  return np.play_state === 'paused' ? { np, paused: true } : null;
}

const quiet = (text: string): NowLineView => ({ tone: 'quiet', parts: [t(text)], art: false });

function retryText(atv: AppleTv): string {
  return atv.retry_in_s === null ? 'Connecting…' : `Asleep or unreachable · Retrying in ${atv.retry_in_s} s`;
}

/** "Playing **Severance** · Apple TV+": the series for TV, else the title. */
export function nowLine(atv: AppleTv, { art = true }: { readonly art?: boolean } = {}): NowLineView {
  if (atv.status === 'needs_repair') {
    return { tone: 'error', parts: [t('The Apple TV turned down the saved pairing.')], art: false };
  }
  if (atv.status === 'connecting') return quiet(retryText(atv));
  const show = shown(atv);
  if (!show) return quiet('Nothing playing');
  const { np, paused } = show;
  const verb = paused ? 'Paused' : 'Playing';
  const what = np.series || np.title;
  const app = np.app_name || np.app_id;
  const parts = what
    ? [t(`${verb} `), b(what), ...(app ? [t(` · ${app}`)] : [])]
    : [t(app ? `${verb} in ${app}` : verb)];
  return { tone: paused ? 'plain' : 'live', parts, art: art && np.has_artwork };
}

/** The rule editor's "Apple TV now" fact. */
export function playingSummary(atv: AppleTv): { readonly text: string; readonly live: boolean } {
  if (atv.status !== 'connected') return { text: STATUS[atv.status].label, live: false };
  const show = shown(atv);
  if (!show) return { text: 'Nothing playing', live: false };
  const app = show.np.app_name || show.np.app_id;
  const verb = show.paused ? 'Paused' : 'Playing';
  return { text: app ? `${verb} · ${app}` : verb, live: !show.paused };
}

/** The director's match (evaluator.now_playing_matches): connected and playing, seeking or loading,
 * in one of the chosen apps, or any app when none are chosen. Paused doesn't match; the hold covers it. */
export function matchesNow(trigger: { readonly apps: readonly string[] }, atv: AppleTv | null): boolean {
  const np = atv?.status === 'connected' ? atv.now_playing : null;
  if (!np || !PLAYING.has(np.play_state)) return false;
  return trigger.apps.length === 0 || (np.app_id !== null && trigger.apps.includes(np.app_id));
}

/** "Apple TV 4K · 192.168.1.31 · Used by 2", and whether to add "App list not paired". */
export function metaLine(atv: AppleTv): { readonly text: string; readonly appListMissing: boolean } {
  const uses = atv.used_by.sources.length + atv.used_by.rules.length;
  const bits = [atv.model, atv.address, uses ? `Used by ${uses}` : null].filter((x): x is string => !!x);
  return { text: bits.join(' · '), appListMissing: !atv.paired.companion };
}

/** "A", "A and B", "A, B and C", each bold. */
function boldList(names: readonly string[]): TextPart[] {
  return names.flatMap((name, i) => [
    ...(i === 0 ? [] : [t(i === names.length - 1 ? ' and ' : ', ')]), b(name),
  ]);
}

const named = (one: string, names: readonly string[]): TextPart[] =>
  (names.length ? [t(`the ${one}${names.length > 1 ? 's' : ''} `), ...boldList(names)] : []);

export interface RemoveNoteView {
  /** In use: a red note and no Remove; free: a confirm with Cancel and Remove. */
  readonly blocked: boolean;
  readonly title: string;
  readonly parts: readonly TextPart[];
}

/** Shown before any DELETE, from `used_by`; the server's 409 shows the same note. */
export function removeNote(atv: AppleTv): RemoveNoteView {
  const { sources, rules } = atv.used_by;
  if (!sources.length && !rules.length) {
    return {
      blocked: false,
      title: `Remove ${atv.name}?`,
      parts: [t('Its pairing is deleted. To add it back you’d type both codes again. Nothing uses it.')],
    };
  }
  const users = [...named('source', sources), ...(sources.length && rules.length ? [t(' and ')] : []), ...named('rule', rules)];
  const [first, ...rest] = users;
  const capital = first ? [t(first.text.charAt(0).toUpperCase() + first.text.slice(1)), ...rest] : [];
  return {
    blocked: true,
    title: `${atv.name} is in use`,
    parts: [...capital, t(' use it. Change them to another Apple TV or delete them, then remove it.')],
  };
}

export interface DashboardAtvLine {
  /** The device name, when there are several. */
  readonly label: string | null;
  readonly line: NowLineView;
  /** Links to Settings. */
  readonly repair: boolean;
}

function dashboardLine(atv: AppleTv): NowLineView {
  if (atv.status === 'needs_repair') return { tone: 'error', parts: [t('Needs re-pair')], art: false };
  if (atv.status === 'connecting') return quiet('Connecting…');
  return nowLine(atv, { art: false });
}

/** The details list's "Apple TV" (or "Apple TVs") entry, under Home Assistant; none without devices. */
export function dashboardLines(devices: readonly AppleTv[]): { readonly key: string | null; readonly lines: readonly DashboardAtvLine[] } {
  if (!devices.length) return { key: null, lines: [] };
  const several = devices.length > 1;
  return {
    key: several ? 'Apple TVs' : 'Apple TV',
    lines: devices.map((d) => ({ label: several ? d.name : null, line: dashboardLine(d), repair: d.status === 'needs_repair' })),
  };
}
