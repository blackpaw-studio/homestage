// Add Apple TV as a pure reducer. The page
// performs the API calls and feeds their results in as actions; this file decides what shows.
// Find → the two-code plan → Code 1 (AirPlay) → Code 2 (Companion) or Skip → Done. Nothing is
// saved until the last code, so an expired session starts over from the plan.
import type { AtvPairResult, FoundAppleTv } from './api';
import { PIN_LENGTH, type WizardError } from './setupModel';

/** add: a found Apple TV; repair: both codes again for a saved one; companion: Code 2 alone. */
export type AddMode = 'add' | 'repair' | 'companion';
export type AddStep = 'find' | 'pair' | 'code1' | 'code2' | 'done';
export type FindPhase = 'scanning' | 'results' | 'empty' | 'ip';
/** ready: no code yet (the plan, or Code 2 after its request failed); starting: Code 2 is being
 * asked for; pin: a code is showing. */
export type CodePhase = 'ready' | 'starting' | 'pin' | 'wrong' | 'expired';

/** The Apple TV being paired: `device` is what `pair/start` takes (a found id, or a saved id). */
export interface AddTarget {
  readonly device: string;
  readonly name: string;
  readonly companion: boolean;
}

export interface AddState {
  readonly mode: AddMode;
  readonly step: AddStep;
  readonly find: FindPhase;
  readonly apple_tvs: readonly FoundAppleTv[];
  readonly selected: string | null;
  readonly ipText: string;
  readonly ipError: string | null;
  /** Token of the IP check in flight (null when idle); an answer only counts while it still matches. */
  readonly ipCheck: number | null;
  readonly target: AddTarget | null;
  readonly code: CodePhase;
  readonly pin: string;
  readonly sessionId: string | null;
  readonly codeShownAt: number | null;
  /** Another pairing (the receiver wizard, or another tab) holds the director's one session. */
  readonly busy: boolean;
  readonly deviceId: string | null;
  /** Done with the app list paired (Code 2 accepted), so rules can filter by app. */
  readonly appList: boolean;
  readonly error: WizardError | null;
}

export type AddAction =
  | { readonly type: 'scanStarted' }
  | { readonly type: 'scanned'; readonly apple_tvs: readonly FoundAppleTv[] }
  | { readonly type: 'select'; readonly id: string }
  | { readonly type: 'enterIp' }
  | { readonly type: 'ipChanged'; readonly text: string }
  | { readonly type: 'ipCheckStarted'; readonly token: number }
  | { readonly type: 'ipCheckFailed'; readonly token: number; readonly code: string }
  | { readonly type: 'ipChecked'; readonly token: number; readonly ip: string; readonly found: FoundAppleTv | null }
  | { readonly type: 'toPair' }
  | { readonly type: 'codeShown'; readonly sessionId: string; readonly at: number }
  | { readonly type: 'pinChanged'; readonly pin: string }
  | { readonly type: 'finished'; readonly result: AtvPairResult; readonly skipped?: boolean }
  | { readonly type: 'retry' }
  | { readonly type: 'back' }
  | { readonly type: 'failed'; readonly code: string };

const BLANK: AddState = {
  mode: 'add', step: 'find', find: 'scanning', apple_tvs: [], selected: null, ipText: '', ipError: null, ipCheck: null,
  target: null, code: 'ready', pin: '', sessionId: null, codeShownAt: null, busy: false, deviceId: null,
  appList: false, error: null,
};

/** A saved Apple TV is re-paired from the plan, or gets its app list from Code 2; with none, add. */
export function initAdd(mode: AddMode, saved: { readonly id: string; readonly name: string } | null = null): AddState {
  if (mode === 'add' || saved === null) return BLANK;
  const target = { device: saved.id, name: saved.name, companion: true };
  return mode === 'repair'
    ? { ...BLANK, mode, step: 'pair', target }
    : { ...BLANK, mode, step: 'code2', code: 'starting', target };
}

const pickable = (list: readonly FoundAppleTv[], id: string | null): boolean =>
  list.some((a) => a.id === id && !a.added);

function scanned(s: AddState, apple_tvs: readonly FoundAppleTv[]): AddState {
  const keep = pickable(apple_tvs, s.selected) ? s.selected : null;
  const first = apple_tvs.find((a) => !a.added);
  return { ...s, apple_tvs, find: apple_tvs.length ? 'results' : 'empty', selected: keep ?? first?.id ?? null };
}

function ipChecked(prev: AddState, ip: string, found: FoundAppleTv | null): AddState {
  const s = { ...prev, ipCheck: null };
  if (!found) {
    return { ...s, ipError: `Nothing answered at ${ip}. Check the address, and that the Apple TV is turned on.` };
  }
  const apple_tvs = [...s.apple_tvs.filter((a) => a.id !== found.id), found];
  if (found.added) {
    return { ...s, apple_tvs, ipError: `${found.name} is already added. Re-pair it from Settings if it needs it.` };
  }
  return { ...s, apple_tvs, selected: found.id, find: 'results', ipError: null };
}

function toPair(s: AddState): AddState {
  const found = selectedFound(s);
  const target = found ? { device: found.id, name: found.name, companion: found.companion } : s.target;
  return target ? { ...s, target, step: 'pair', code: 'ready', busy: false, error: null } : s;
}

/** Code 2 waits for its own code; anything done saves the device. */
function finished(s: AddState, result: AtvPairResult, skipped: boolean): AddState {
  if (!result.done && result.next === 'companion') {
    return { ...s, step: 'code2', code: 'starting', pin: '', codeShownAt: null, error: null };
  }
  const appList = !skipped && s.step === 'code2';
  return { ...s, step: 'done', deviceId: result.device_id, appList, error: null };
}

function back(s: AddState): AddState {
  switch (s.step) {
    case 'find':
      return s.find === 'ip' ? { ...s, find: s.apple_tvs.length ? 'results' : 'empty', ipError: null, ipCheck: null } : s;
    case 'pair':
      return s.mode === 'add' ? { ...s, step: 'find', find: s.apple_tvs.length ? 'results' : 'scanning', busy: false } : s;
    case 'code1':
    case 'code2': // the page cancels the session on the server first
      return s.mode === 'companion' ? s : { ...s, step: 'pair', code: 'ready', sessionId: null, pin: '', codeShownAt: null };
    default:
      return s;
  }
}

const SESSION_GONE = new Set(['expired', 'no_session']);

function failed(prev: AddState, code: string): AddState {
  if (code === 'pin_mismatch') return { ...prev, code: 'wrong', error: null };
  // A failed request for Code 2 waits for "Show code" instead of asking again by itself.
  const s = prev.code === 'starting' ? { ...prev, code: 'ready' as const } : prev;
  if (code === 'busy') return { ...s, busy: true, error: null };
  if (SESSION_GONE.has(code)) {
    const gone = { ...s, code: 'expired' as const, sessionId: null, pin: '', codeShownAt: null, error: null };
    return s.mode === 'companion' ? gone : { ...gone, step: 'pair' };
  }
  return { ...s, error: atvErrorCopy(code, s.target?.name ?? selectedFound(s)?.name ?? 'your Apple TV') };
}

export function reduce(s: AddState, a: AddAction): AddState {
  switch (a.type) {
    case 'scanStarted': return { ...s, find: 'scanning', error: null, ipCheck: null };
    case 'scanned': return scanned(s, a.apple_tvs);
    case 'select': return pickable(s.apple_tvs, a.id) ? { ...s, selected: a.id } : s;
    case 'enterIp': return { ...s, find: 'ip', ipError: null };
    case 'ipChanged': return { ...s, ipText: a.text, ipError: null, ipCheck: null };
    case 'ipCheckStarted': return s.ipCheck === null ? { ...s, ipCheck: a.token, ipError: null } : s;
    case 'ipCheckFailed': return s.ipCheck === a.token ? failed({ ...s, ipCheck: null }, a.code) : s;
    case 'ipChecked': return s.ipCheck === a.token ? ipChecked(s, a.ip, a.found) : s; // stale answers are ignored
    case 'toPair': return toPair(s);
    case 'codeShown': {
      const step = s.step === 'code2' ? 'code2' : 'code1';
      return { ...s, step, code: 'pin', pin: '', sessionId: a.sessionId, codeShownAt: a.at, busy: false, error: null };
    }
    case 'pinChanged':
      // After a wrong code the Apple TV needs a new one first (codeShown), as in the wizard.
      return s.code === 'pin' ? { ...s, pin: a.pin.replace(/[^0-9]/g, '').slice(0, PIN_LENGTH) } : s;
    case 'finished': return finished(s, a.result, a.skipped ?? false);
    case 'retry': return { ...s, busy: false, error: null };
    case 'back': return { ...back(s), error: null };
    case 'failed': return failed(s, a.code);
  }
}

// ---- selectors -------------------------------------------------------------------------------

export const STEP_NAMES = ['Find', 'Code 1', 'Code 2'] as const;
const STEP_INDEX: Readonly<Record<AddStep, number>> = { find: 0, pair: 1, code1: 1, code2: 2, done: 3 };

/** 0..2 for the step bar, 3 when every step is done. */
export const stepIndex = (s: AddState): number => STEP_INDEX[s.step];

export const selectedFound = (s: AddState): FoundAppleTv | null =>
  s.apple_tvs.find((a) => a.id === s.selected) ?? null;

export function atvErrorCopy(code: string, name: string): WizardError {
  switch (code) {
    case 'unreachable':
      return { title: `Can’t reach ${name}`, body: 'Check that the Apple TV is awake and on this network, then try again.' };
    case 'refused':
      return { title: `${name} didn’t accept the pairing`, body: 'Wake the Apple TV, then show a new code.' };
    case 'too_many':
      return { title: 'You’ve reached 5 Apple TVs', body: 'Remove one in Settings to add another.' };
    case 'not_paired':
      return { title: `${name} needs both codes again`, body: 'Its AirPlay pairing is gone. Re-pair it from Settings.' };
    case 'not_found':
      return { title: `${name} isn’t in the list anymore`, body: 'Scan again, then pick it.' };
    case 'save_failed':
      return { title: 'The pairing couldn’t be saved', body: 'Nothing changed. Show a new code to pair again.' };
    case 'bad_ip':
      return { title: 'Use the Apple TV’s address on your home network', body: 'It looks like 192.168.1.20.' };
    default:
      return { title: 'That didn’t work', body: 'Try again in a moment.' };
  }
}
