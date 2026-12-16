// The receiver setup wizard as a pure reducer. The page
// performs the API calls and feeds their results in as actions; this file decides what shows.
import type { FoundReceiver, NetworkInfo, ReceiverInfo } from './api';
import type { SetupMode } from './navigation';

export const DEFAULT_CLIENT_NAME = 'HomeStage';
/** The Pairing name field's cap (the server allows 64). */
export const CLIENT_NAME_MAX = 40;
/** A pairing session lasts two minutes from its last step. */
export const SESSION_TTL_MS = 120_000;
export const PIN_LENGTH = 4;

export type Step = 'find' | 'pair' | 'network' | 'test' | 'done';
export type FindPhase = 'scanning' | 'results' | 'empty' | 'ip';
/** checking: re-pair is looking for the receiver at its known address. */
export type PairPhase = 'checking' | 'ready' | 'pin' | 'wrong' | 'expired';
export type TestPhase = 'starting' | 'playing' | 'ended' | 'dont';

export interface WizardError {
  readonly title: string;
  readonly body: string;
}

export interface WizardState {
  readonly mode: SetupMode;
  readonly managed: boolean;
  /** The receiver in use before the wizard (re-pair names it and checks its address). */
  readonly known: { readonly name: string; readonly ip: string } | null;
  readonly step: Step;
  readonly find: FindPhase;
  readonly findNotice: string | null;
  readonly receivers: readonly FoundReceiver[];
  readonly selected: string | null;
  readonly ipText: string;
  readonly ipError: string | null;
  /** Token of the IP check in flight (null when idle); an answer only counts while it still matches. */
  readonly ipCheck: number | null;
  readonly pair: PairPhase;
  readonly clientName: string;
  readonly pin: string;
  readonly sessionId: string | null;
  readonly codeShownAt: number | null;
  readonly network: NetworkInfo | null;
  readonly networkSkipped: boolean;
  readonly bindIp: string | null;
  readonly test: TestPhase;
  readonly testEndsAt: number | null;
  readonly error: WizardError | null;
}

export type WizardAction =
  | { readonly type: 'scanStarted' }
  | { readonly type: 'scanned'; readonly receivers: readonly FoundReceiver[] }
  | { readonly type: 'select'; readonly id: string }
  | { readonly type: 'enterIp' }
  | { readonly type: 'ipChanged'; readonly text: string }
  | { readonly type: 'ipCheckStarted'; readonly token: number }
  | { readonly type: 'ipCheckFailed'; readonly token: number; readonly code: string }
  | { readonly type: 'ipChecked'; readonly token: number; readonly ip: string; readonly found: FoundReceiver | null }
  | { readonly type: 'toPair' }
  | { readonly type: 'repairFound'; readonly found: FoundReceiver }
  | { readonly type: 'repairMissing' }
  | { readonly type: 'nameChanged'; readonly text: string }
  | { readonly type: 'codeShown'; readonly sessionId: string; readonly at: number }
  | { readonly type: 'pinChanged'; readonly pin: string }
  | { readonly type: 'sessionEnded' }
  | { readonly type: 'paired' }
  | { readonly type: 'networkLoaded'; readonly network: NetworkInfo }
  | { readonly type: 'pickAddress'; readonly ip: string }
  | { readonly type: 'testStarting' }
  | { readonly type: 'testStarted'; readonly seconds: number; readonly at: number }
  | { readonly type: 'testEnded' }
  | { readonly type: 'dont' }
  | { readonly type: 'committed' }
  | { readonly type: 'back' }
  | { readonly type: 'failed'; readonly code: string };

export function initWizard(mode: SetupMode, receiver: ReceiverInfo | null): WizardState {
  const known = receiver?.configured && receiver.name && receiver.ip ? { name: receiver.name, ip: receiver.ip } : null;
  const repair = mode === 'repair' && known !== null;
  return {
    mode: repair ? 'repair' : mode === 'repair' ? 'first' : mode,
    managed: receiver?.managed_by_config ?? false,
    known,
    step: repair ? 'pair' : 'find',
    find: 'scanning',
    findNotice: null,
    receivers: [],
    selected: null,
    ipText: '',
    ipError: null,
    ipCheck: null,
    pair: repair ? 'checking' : 'ready',
    clientName: receiver?.client_name ?? DEFAULT_CLIENT_NAME,
    pin: '',
    sessionId: null,
    codeShownAt: null,
    network: null,
    networkSkipped: false,
    bindIp: null,
    test: 'starting',
    testEndsAt: null,
    error: null,
  };
}

const withReceiver = (list: readonly FoundReceiver[], found: FoundReceiver): readonly FoundReceiver[] =>
  [...list.filter((r) => r.id !== found.id), found];

function scanned(s: WizardState, receivers: readonly FoundReceiver[]): WizardState {
  const keep = receivers.some((r) => r.id === s.selected) ? s.selected : null;
  const first = receivers.find((r) => r.homeview) ?? receivers[0];
  return { ...s, receivers, find: receivers.length ? 'results' : 'empty', selected: keep ?? first?.id ?? null };
}

function networkLoaded(s: WizardState, network: NetworkInfo): WizardState {
  const only = network.fixed ?? (network.addresses.length === 1 ? network.addresses[0]!.ip : null);
  if (only !== null) return { ...s, network, networkSkipped: true, bindIp: only, step: 'test', test: 'starting' };
  const pick = network.recommended ?? network.addresses[0]?.ip ?? null;
  return { ...s, network, networkSkipped: false, bindIp: pick, step: 'network' };
}

function back(s: WizardState): WizardState {
  switch (s.step) {
    case 'find':
      return s.find === 'ip' ? { ...s, find: s.receivers.length ? 'results' : 'empty', ipError: null, ipCheck: null } : s;
    case 'pair': // the page cancels the session on the server first
      return { ...s, step: 'find', find: s.receivers.length ? 'results' : 'scanning', sessionId: null, pin: '',
        codeShownAt: null, pair: 'ready' };
    case 'network':
      return { ...s, step: 'pair', pair: 'ready' };
    case 'test':
      return s.networkSkipped ? { ...s, step: 'pair', pair: 'ready' } : { ...s, step: 'network' };
    default:
      return s;
  }
}

const PIN_GONE = new Set(['expired', 'no_session']);
const START_OVER = new Set(['test_failed', 'save_failed']);

function failed(s: WizardState, code: string): WizardState {
  const error = errorCopy(code, selectedReceiver(s)?.name ?? s.known?.name ?? 'your HomeView');
  if (code === 'pin_mismatch') return { ...s, pair: 'wrong', error: null };
  if (PIN_GONE.has(code)) return { ...s, step: 'pair', pair: 'expired', sessionId: null, pin: '', error: null };
  if (START_OVER.has(code)) return { ...s, step: 'pair', pair: 'ready', sessionId: null, pin: '', error };
  if (s.step === 'test') return { ...s, test: 'ended', error };
  return { ...s, error };
}

export function reduce(s: WizardState, a: WizardAction): WizardState {
  switch (a.type) {
    case 'scanStarted': return { ...s, find: 'scanning', error: null, ipCheck: null };
    case 'scanned': return scanned(s, a.receivers);
    case 'select': return { ...s, selected: a.id };
    case 'enterIp': return { ...s, find: 'ip', ipError: null, findNotice: null };
    case 'ipChanged': return { ...s, ipText: a.text, ipError: null, ipCheck: null };
    case 'ipCheckStarted': return s.ipCheck === null ? { ...s, ipCheck: a.token, ipError: null } : s;
    case 'ipCheckFailed': return s.ipCheck === a.token ? failed({ ...s, ipCheck: null }, a.code) : s;
    case 'ipChecked':
      if (s.ipCheck !== a.token) return s; // the field changed or the user left: this answer is stale
      return a.found
        ? { ...s, receivers: withReceiver(s.receivers, a.found), selected: a.found.id, find: 'results', ipError: null, ipCheck: null }
        : { ...s, ipCheck: null, ipError: `Nothing answered at ${a.ip}. Check the address, and that the HomeView is turned on.` };
    case 'toPair': return { ...s, step: 'pair', pair: 'ready', error: null };
    case 'repairFound':
      return { ...s, receivers: withReceiver(s.receivers, a.found), selected: a.found.id, pair: 'ready' };
    case 'repairMissing': {
      const where = s.known ? `${s.known.name} wasn’t at ${s.known.ip}. Pick it from the list.` : null;
      return { ...s, step: 'find', find: 'scanning', findNotice: where };
    }
    case 'nameChanged': return { ...s, clientName: a.text.slice(0, CLIENT_NAME_MAX) };
    case 'codeShown':
      return { ...s, step: 'pair', pair: 'pin', pin: '', sessionId: a.sessionId, codeShownAt: a.at, error: null };
    case 'pinChanged':
      return s.pair === 'pin' ? { ...s, pin: a.pin.replace(/[^0-9]/g, '').slice(0, PIN_LENGTH) } : s;
    case 'sessionEnded': return { ...s, sessionId: null, pin: '', codeShownAt: null, pair: 'ready' };
    case 'paired': return { ...s, error: null };
    case 'networkLoaded': return networkLoaded(s, a.network);
    case 'pickAddress': return { ...s, bindIp: a.ip };
    case 'testStarting': return { ...s, step: 'test', test: 'starting', error: null };
    case 'testStarted': return { ...s, step: 'test', test: 'playing', testEndsAt: a.at + a.seconds * 1000, error: null };
    case 'testEnded': return s.test === 'playing' ? { ...s, test: 'ended' } : s;
    case 'dont': return { ...s, test: 'dont' };
    case 'committed': return { ...s, step: 'done', error: null };
    case 'back': return { ...back(s), error: null };
    case 'failed': return failed(s, a.code);
  }
}

// ---- selectors -------------------------------------------------------------------------------

const STEP_INDEX: Readonly<Record<Step, number>> = { find: 0, pair: 1, network: 2, test: 3, done: 4 };
export const STEP_NAMES = ['Find', 'Pair', 'Network', 'Test'] as const;

/** 0..3 for the current step, 4 when every step is done. */
export const stepIndex = (s: WizardState): number => STEP_INDEX[s.step];

export const selectedReceiver = (s: WizardState): FoundReceiver | null =>
  s.receivers.find((r) => r.id === s.selected) ?? null;

export const groupReceivers = (list: readonly FoundReceiver[]) => ({
  homeview: list.filter((r) => r.homeview),
  other: list.filter((r) => !r.homeview),
});

export const pairingName = (text: string): string => text.trim() || DEFAULT_CLIENT_NAME;

const mmss = (ms: number): string => {
  const total = Math.max(0, Math.ceil(ms / 1000));
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`;
};

/** "1:42": what is left of the two-minute session since the code was shown. */
export const codeExpiresIn = (now: number, shownAt: number): string => mmss(shownAt + SESSION_TTL_MS - now);

/** Whole seconds left on the test card (0 once it has stopped). */
export const countdownLeft = (s: WizardState, now: number): number =>
  s.testEndsAt === null ? 0 : Math.max(0, Math.ceil((s.testEndsAt - now) / 1000));

export function errorCopy(code: string, name: string): WizardError {
  switch (code) {
    case 'unreachable':
      return { title: `Can’t reach ${name}`, body: 'Check that the HomeView is on and on this network, then try again.' };
    case 'refused':
      return { title: `${name} didn’t accept the pairing`, body: 'Wake the HomeView, then show a new code.' };
    case 'busy':
      return { title: 'Setup is open somewhere else', body: 'Finish or cancel it there, or try again in two minutes.' };
    case 'test_failed':
      return { title: 'The test picture didn’t play', body: 'Nothing changed. Show a new code to pair again.' };
    case 'receiver_busy':
      return { title: 'Something else is playing on the HomeView', body: 'Stop it there, then play the test again.' };
    case 'save_failed':
      return { title: 'The pairing couldn’t be saved', body: 'Nothing changed. Show a new code to pair again.' };
    case 'bad_address':
      return { title: 'That address can’t be used', body: 'Pick another of this director’s addresses.' };
    case 'bad_ip':
      return { title: 'Use the HomeView’s address on your home network', body: 'It looks like 192.168.1.20.' };
    case 'managed_by_config':
      return { title: 'Managed by your config file', body: 'Edit the receiver there and restart the director.' };
    case 'not_found':
      return { title: `${name} isn’t in the list anymore`, body: 'Scan again, then pick it.' };
    default:
      return { title: 'That didn’t work', body: 'Try again in a moment.' };
  }
}

export interface DeviceKind {
  readonly label: string;
  readonly icon: 'tv' | 'box' | 'speaker';
}

/** How a found receiver reads in the pick list: HomeView first, the rest by model family. */
export function deviceKind(found: FoundReceiver): DeviceKind {
  const model = found.model ?? '';
  if (found.homeview) return { label: 'HomeView', icon: 'tv' };
  if (model.startsWith('AppleTV')) return { label: 'Apple TV', icon: 'box' };
  if (model.startsWith('AudioAccessory')) return { label: 'HomePod', icon: 'speaker' };
  return { label: found.model ?? 'AirPlay device', icon: 'tv' };
}
