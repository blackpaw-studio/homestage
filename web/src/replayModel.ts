// The card editor's replay pane, as a model: which moment, the instant being shown, the frame for
// it. Scrubs are debounced, a newer request aborts and replaces an older one, and a response that
// still arrives late is dropped; the last frame stays up until the next one lands.
import type { Api, Moment } from './api';
import { fromZonedLocal } from './format';

export const REPLAY_DEBOUNCE_MS = 200;
const MINUTE_MS = 60_000;
const DAY_MS = 86_400_000;
const MAX_AGE_MS = 30 * DAY_MS;
/** Stay this far inside "now" and "30 days ago", so client clock skew never gets a 400. */
const EDGE_MARGIN_MS = 5_000;
const STEP_FIRST_SPAN_MS = 15 * MINUTE_MS;
const STEP_MAX_SPAN_MS = 12 * 60 * MINUTE_MS;
const STEP_MIN_SPAN_MS = 1_000;
/** The server returns at most this many changes, the earliest first. */
export const CHANGES_CAP = 500;
const MAX_STEP_REQUESTS = 12;

export interface Timers {
  set(fn: () => void, ms: number): unknown;
  clear(handle: unknown): void;
}

export interface ReplayState {
  /** `moments`: pick one of the card's past activations. `picker`: pick any time (none found). */
  readonly mode: 'moments' | 'picker';
  readonly loaded: boolean;
  readonly moments: readonly Moment[];
  readonly selected: number | null;
  /** The instant shown, or null until one is chosen. */
  readonly t: Date | null;
  readonly frame: Blob | null;
  /** A frame is on its way. */
  readonly busy: boolean;
  readonly error: string | null;
}

export interface ReplayDeps {
  readonly api: Api;
  readonly sourceId: string;
  readonly timers: Timers;
  readonly now: () => Date;
  /** The director's IANA zone, for reading a picked local time. */
  readonly tz: string;
}

export interface Replay {
  state(): ReplayState;
  /** The slider's span for the current mode and moment. */
  range(): { readonly min: Date; readonly max: Date };
  load(): Promise<void>;
  /** Draw the current instant again (the card was saved), keeping the moments and the last frame up. */
  refresh(): void;
  /** What the picker input may offer: whole minutes inside range(), so pick() never refuses one. */
  pickerBounds(): { readonly min: Date; readonly max: Date };
  select(index: number): void;
  scrub(t: Date): void;
  step(direction: 1 | -1): Promise<void>;
  /** A datetime-local value, read on the director's wall clock. */
  pick(local: string): void;
  dispose(): void;
}

const messageOf = (e: unknown) => (e instanceof Error ? e.message : 'The replay didn’t load.');
const isAbort = (e: unknown) => e instanceof DOMException && e.name === 'AbortError';

export function createReplay(deps: ReplayDeps, onChange: (state: ReplayState) => void): Replay {
  const { api, sourceId, timers, now, tz } = deps;
  let state: ReplayState = {
    mode: 'moments', loaded: false, moments: [], selected: null, t: null, frame: null, busy: false, error: null,
  };
  let debounce: unknown = null;
  let frameCtl: AbortController | null = null;
  let frameSeq = 0;
  let stepCtl: AbortController | null = null;
  let disposed = false;

  const set = (patch: Partial<ReplayState>) => {
    if (disposed) return;
    state = { ...state, ...patch };
    onChange(state);
  };

  const replayable = () => ({ min: now().getTime() - MAX_AGE_MS + EDGE_MARGIN_MS, max: now().getTime() - EDGE_MARGIN_MS });

  const range = () => {
    const open = replayable();
    const moment = state.selected === null ? undefined : state.moments[state.selected];
    if (state.mode === 'picker' || !moment) return { min: new Date(open.min), max: new Date(open.max) };
    const start = Math.max(Date.parse(moment.start), open.min);
    const end = moment.end === null ? open.max : Math.min(Date.parse(moment.end), open.max);
    return { min: new Date(start), max: new Date(Math.max(start, end)) };
  };

  const clamp = (t: Date) => {
    const { min, max } = range();
    return new Date(Math.min(Math.max(t.getTime(), min.getTime()), max.getTime()));
  };

  const cancelDebounce = () => {
    if (debounce !== null) timers.clear(debounce);
    debounce = null;
  };

  const requestFrame = () => {
    cancelDebounce();
    const t = state.t;
    if (!t || disposed) return;
    frameCtl?.abort();
    const ctl = new AbortController();
    frameCtl = ctl;
    const seq = ++frameSeq;
    set({ busy: true, error: null });
    api.snapshot(sourceId, ctl.signal, t.toISOString()).then(
      (snap) => { if (seq === frameSeq) set({ frame: snap.blob, busy: false, error: null }); },
      (e: unknown) => { if (seq === frameSeq && !ctl.signal.aborted && !isAbort(e)) set({ busy: false, error: messageOf(e) }); },
    );
  };

  /** The nearest recorded change in `direction` from `t` within [lo, hi], widening the search as needed. */
  const neighbor = async (direction: 1 | -1, t: Date, lo: Date, hi: Date, signal: AbortSignal): Promise<Date | null> => {
    let edge = t.getTime();
    let span = STEP_FIRST_SPAN_MS;
    for (let requests = 0; requests < MAX_STEP_REQUESTS; requests++) {
      const bound = direction > 0 ? Math.min(hi.getTime(), edge + span) : Math.max(lo.getTime(), edge - span);
      if (bound === edge) return null;
      const [from, to] = direction > 0 ? [edge, bound] : [bound, edge];
      const list = await api.cardChanges(sourceId, new Date(from).toISOString(), new Date(to).toISOString(), signal);
      const found = list.map((s) => Date.parse(s))
        .filter((ms) => (direction > 0 ? ms > t.getTime() : ms < t.getTime()) && ms >= lo.getTime() && ms <= hi.getTime());
      if (found.length > 0) {
        // A full list was cut at the cap, earliest first: going backwards the nearest ones are missing.
        if (direction < 0 && list.length >= CHANGES_CAP && span > STEP_MIN_SPAN_MS) {
          span = Math.max(STEP_MIN_SPAN_MS, span / 4);
          continue;
        }
        return new Date(direction > 0 ? Math.min(...found) : Math.max(...found));
      }
      edge = bound;
      span = Math.min(span * 4, STEP_MAX_SPAN_MS);
    }
    return null;
  };

  const replay: Replay = {
    state: () => state,
    range,

    async load() {
      try {
        const { moments } = await api.cardMoments(sourceId);
        if (disposed) return;
        set({ loaded: true, moments, mode: moments.length > 0 ? 'moments' : 'picker', error: null });
        if (moments.length > 0) replay.select(0);
      } catch (e) {
        set({ loaded: true, error: messageOf(e) }); // set() ignores a disposed model
      }
    },

    refresh: requestFrame,

    pickerBounds() {
      const open = replayable();
      return { min: new Date(Math.ceil(open.min / MINUTE_MS) * MINUTE_MS), max: new Date(Math.floor(open.max / MINUTE_MS) * MINUTE_MS) };
    },

    select(index) {
      if (disposed || !state.moments[index]) return;
      cancelDebounce();
      stepCtl?.abort();
      set({ selected: index });
      set({ t: range().min });
      requestFrame();
    },

    scrub(t) {
      if (disposed) return;
      stepCtl?.abort();
      set({ t: clamp(t) });
      cancelDebounce();
      debounce = timers.set(requestFrame, REPLAY_DEBOUNCE_MS);
    },

    async step(direction) {
      const from = state.t;
      if (!from || disposed) return;
      stepCtl?.abort();
      const ctl = new AbortController();
      stepCtl = ctl;
      const { min, max } = range();
      try {
        const found = await neighbor(direction, from, min, max, ctl.signal);
        if (ctl.signal.aborted || found === null) return;
        set({ t: found });
        requestFrame();
      } catch (e) {
        if (!ctl.signal.aborted && !isAbort(e)) set({ error: messageOf(e) });
      }
    },

    pick(local) {
      if (disposed) return;
      const t = fromZonedLocal(local, tz);
      const { min, max } = range();
      if (t === null || t < min || t > max) {
        set({ error: 'Pick a time within the last 30 days.' });
        return;
      }
      stepCtl?.abort();
      set({ t, error: null });
      requestFrame();
    },

    dispose() {
      disposed = true;
      cancelDebounce();
      frameCtl?.abort();
      stepCtl?.abort();
      frameSeq++;
    },
  };
  return replay;
}
