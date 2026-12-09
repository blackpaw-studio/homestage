import { describe, expect, it } from 'vitest';
import type { Api, Moment, MomentsResponse, Snapshot } from './api';
import { toZonedLocal } from './format';
import { REPLAY_DEBOUNCE_MS, createReplay, type ReplayState, type Timers } from './replayModel';

const TZ = 'America/New_York';
const NOW = new Date('2026-12-06T12:00:00Z');
const MIN = 60_000;
const iso = (offsetMin: number, base = NOW) => new Date(base.getTime() + offsetMin * MIN).toISOString();
const MOMENT: Moment = { rule_id: 'r', rule_name: 'Dashbird', start: iso(-300), end: iso(-250) };
const LIVE: Moment = { rule_id: 'r', rule_name: 'Dashbird', start: iso(-30), end: null };

interface Pending<T> { resolve(v: T): void; reject(e: unknown): void; signal?: AbortSignal; args: unknown[] }

function deferred<T>(args: unknown[], signal?: AbortSignal): Pending<T> & { promise: Promise<T> } {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject, signal, args };
}

class FakeTimers implements Timers {
  private next = 1;
  readonly pending = new Map<number, { fn: () => void; ms: number }>();
  set(fn: () => void, ms: number) { const id = this.next++; this.pending.set(id, { fn, ms }); return id; }
  clear(handle: unknown) { this.pending.delete(handle as number); }
  fire() { const all = [...this.pending.values()]; this.pending.clear(); all.forEach((t) => t.fn()); }
}

function setup(moments: MomentsResponse = { moments: [MOMENT], retention_start: null }, changes: string[][] = [],
  momentsGate: Promise<void> = Promise.resolve()) {
  const frames: Array<Pending<Snapshot>> = [];
  let momentsCalls = 0;
  const changeCalls: Array<{ start: string; end: string }> = [];
  const queue = [...changes];
  const api = {
    cardMoments: async () => { momentsCalls++; await momentsGate; return moments; },
    cardChanges: async (_id: string, start: string, end: string) => {
      changeCalls.push({ start, end });
      return queue.shift() ?? [];
    },
    snapshot: (id: string, signal?: AbortSignal, at?: string) => {
      const d = deferred<Snapshot>([id, at], signal);
      frames.push(d);
      return d.promise;
    },
  } as unknown as Api;
  const timers = new FakeTimers();
  const states: ReplayState[] = [];
  const replay = createReplay({ api, sourceId: 'delivery', timers, now: () => NOW, tz: TZ }, (s) => states.push(s));
  const shot = (name: string): Snapshot => ({ blob: new Blob([name]), sourceWidth: 1088, sourceHeight: 1088 });
  const flush = () => new Promise<void>((r) => setTimeout(r, 0));
  const frame = (i: number) => {
    const f = frames[i];
    if (!f) throw new Error(`no frame request ${i}`);
    return f;
  };
  return { replay, frames, frame, momentsCalls: () => momentsCalls, timers, states, changeCalls, shot, flush };
}

describe('load', () => {
  it('selects the newest moment, shows its start and asks for that frame at once', async () => {
    const t = setup();
    await t.replay.load();
    expect(t.replay.state().mode).toBe('moments');
    expect(t.replay.state().selected).toBe(0);
    expect(t.replay.state().t?.toISOString()).toBe(MOMENT.start);
    expect(t.frames.map((f) => f.args)).toEqual([['delivery', MOMENT.start]]);
  });

  it('with no moments offers the picker over the last 30 days, ending just before now', async () => {
    const t = setup({ moments: [], retention_start: null });
    await t.replay.load();
    const state = t.replay.state();
    expect(state.mode).toBe('picker');
    expect(t.frames).toHaveLength(0);
    const { min, max } = t.replay.range();
    expect(NOW.getTime() - min.getTime()).toBeGreaterThanOrEqual(30 * 24 * 60 * MIN - 60_000);
    expect(NOW.getTime() - min.getTime()).toBeLessThanOrEqual(30 * 24 * 60 * MIN);
    expect(max.getTime()).toBeLessThan(NOW.getTime());
  });

  it('says so when the moments cannot be read', async () => {
    const failing = createReplay({
      api: { cardMoments: async () => { throw new Error('Home Assistant isn’t connected.'); } } as unknown as Api,
      sourceId: 'd', timers: new FakeTimers(), now: () => NOW, tz: TZ,
    }, () => undefined);
    await failing.load();
    expect(failing.state().error).toBe('Home Assistant isn’t connected.');
  });
});

describe('range', () => {
  it('spans a finished moment exactly', async () => {
    const t = setup();
    await t.replay.load();
    expect(t.replay.range().min.toISOString()).toBe(MOMENT.start);
    expect(t.replay.range().max.toISOString()).toBe(MOMENT.end);
  });

  it('ends an in-progress moment at now, just before it', async () => {
    const t = setup({ moments: [LIVE], retention_start: null });
    await t.replay.load();
    const max = t.replay.range().max;
    expect(max.getTime()).toBeLessThan(NOW.getTime());
    expect(NOW.getTime() - max.getTime()).toBeLessThanOrEqual(60_000);
  });
});

describe('scrub', () => {
  it('moves the readout at once and sends one request for five quick scrubs', async () => {
    const t = setup();
    await t.replay.load();
    t.frames.length = 0;
    for (let i = 1; i <= 5; i++) t.replay.scrub(new Date(Date.parse(MOMENT.start) + i * MIN));
    expect(t.replay.state().t?.toISOString()).toBe(iso(5, new Date(MOMENT.start)));
    expect(t.frames).toHaveLength(0);
    expect([...t.timers.pending.values()].map((p) => p.ms)).toEqual([REPLAY_DEBOUNCE_MS]);
    t.timers.fire();
    expect(t.frames.map((f) => f.args)).toEqual([['delivery', iso(5, new Date(MOMENT.start))]]);
  });

  it('keeps the last frame on screen until the next one arrives', async () => {
    const t = setup();
    await t.replay.load();
    const first = t.shot('first');
    t.frame(0).resolve(first);
    await t.flush();
    t.replay.scrub(new Date(Date.parse(MOMENT.start) + MIN));
    t.timers.fire();
    expect(t.replay.state().frame).toBe(first.blob);
    expect(t.replay.state().busy).toBe(true);
    const second = t.shot('second');
    t.frame(1).resolve(second);
    await t.flush();
    expect(t.replay.state().frame).toBe(second.blob);
    expect(t.replay.state().busy).toBe(false);
  });

  it('aborts the request a newer one replaces and drops its late response', async () => {
    const t = setup();
    await t.replay.load();
    t.frame(0).resolve(t.shot('start'));
    await t.flush();
    t.replay.scrub(new Date(Date.parse(MOMENT.start) + MIN));
    t.timers.fire();
    t.replay.scrub(new Date(Date.parse(MOMENT.start) + 2 * MIN));
    t.timers.fire();
    const older = t.frame(1);
    const newer = t.frame(2);
    expect(older.signal?.aborted).toBe(true);
    expect(newer.signal?.aborted).toBe(false);
    const newest = t.shot('newest');
    newer.resolve(newest);
    await t.flush();
    older.resolve(t.shot('older'));
    await t.flush();
    expect(t.replay.state().frame).toBe(newest.blob);
  });

  it('shows a failed frame as an error without losing the last good one', async () => {
    const t = setup();
    await t.replay.load();
    const good = t.shot('good');
    t.frame(0).resolve(good);
    await t.flush();
    t.replay.scrub(new Date(Date.parse(MOMENT.start) + MIN));
    t.timers.fire();
    t.frame(1).reject(new Error('The replay frame didn’t draw.'));
    await t.flush();
    expect(t.replay.state().error).toBe('The replay frame didn’t draw.');
    expect(t.replay.state().frame).toBe(good.blob);
  });

  it('does not report a request it aborted itself', async () => {
    const t = setup();
    await t.replay.load();
    t.replay.scrub(new Date(Date.parse(MOMENT.start) + MIN));
    t.timers.fire();
    t.frame(0).reject(new DOMException('aborted', 'AbortError'));
    await t.flush();
    expect(t.replay.state().error).toBeNull();
  });

  it('clamps a scrub to the moment', async () => {
    const t = setup();
    await t.replay.load();
    t.replay.scrub(new Date(Date.parse(MOMENT.end!) + 10 * MIN));
    expect(t.replay.state().t?.toISOString()).toBe(MOMENT.end);
  });
});

describe('select', () => {
  it('jumps to another moment, dropping a pending scrub', async () => {
    const other: Moment = { ...MOMENT, start: iso(-900), end: iso(-850) };
    const t = setup({ moments: [MOMENT, other], retention_start: null });
    await t.replay.load();
    t.replay.scrub(new Date(Date.parse(MOMENT.start) + MIN));
    t.replay.select(1);
    expect(t.timers.pending.size).toBe(0);
    expect(t.replay.state().t?.toISOString()).toBe(other.start);
    expect(t.frames.at(-1)?.args).toEqual(['delivery', other.start]);
  });
});

describe('step', () => {
  const at = (m: number) => iso(m, new Date(MOMENT.start));

  it('goes to the next recorded change after now, and back to the previous one', async () => {
    const t = setup({ moments: [{ ...MOMENT, end: iso(-200) }], retention_start: null },
      [[at(10), at(30)], [at(10), at(30)]]);
    await t.replay.load();
    await t.replay.step(1);
    expect(t.replay.state().t?.toISOString()).toBe(at(10));
    expect(t.frames.at(-1)?.args).toEqual(['delivery', at(10)]);
    await t.replay.step(-1);
    expect(t.replay.state().t).toBeTruthy();
  });

  it('steps back to the nearest earlier change', async () => {
    const t = setup({ moments: [{ ...MOMENT, end: iso(-200) }], retention_start: null }, [[at(10), at(30)]]);
    await t.replay.load();
    t.replay.scrub(new Date(at(40)));
    await t.replay.step(-1);
    expect(t.replay.state().t?.toISOString()).toBe(at(30));
  });

  it('stays put at the moment’s edges', async () => {
    const t = setup({ moments: [{ ...MOMENT, end: iso(-290) }], retention_start: null });
    await t.replay.load();
    const before = t.replay.state().t;
    await t.replay.step(1);
    await t.replay.step(-1);
    expect(t.replay.state().t).toEqual(before);
  });

  it('widens its search when nothing changed nearby', async () => {
    const t = setup({ moments: [{ ...MOMENT, start: iso(-1000), end: iso(-100) }], retention_start: null },
      [[], [], [new Date(Date.parse(iso(-1000)) + 200 * MIN).toISOString()]]);
    await t.replay.load();
    await t.replay.step(1);
    expect(t.changeCalls.length).toBe(3);
    const spans = t.changeCalls.map((c) => Date.parse(c.end) - Date.parse(c.start));
    expect(spans[1] ?? 0).toBeGreaterThan(spans[0] ?? Infinity);
    expect(t.replay.state().t?.toISOString()).toBe(new Date(Date.parse(iso(-1000)) + 200 * MIN).toISOString());
  });

  it('never asks the server for more than 24 hours at once', async () => {
    const t = setup({ moments: [{ ...MOMENT, start: iso(-60 * 24 * 10), end: iso(-100) }], retention_start: null });
    await t.replay.load();
    await t.replay.step(1);
    for (const c of t.changeCalls) expect(Date.parse(c.end) - Date.parse(c.start)).toBeLessThanOrEqual(24 * 60 * MIN);
  });

  it('narrows a backward search when the server hit its 500-change cap', async () => {
    const dense = Array.from({ length: 500 }, (_, i) => at(100 + i / 100));
    const t = setup({ moments: [{ ...MOMENT, end: iso(-100) }], retention_start: null }, [dense, [at(150)]]);
    await t.replay.load();
    t.replay.scrub(new Date(at(160)));
    await t.replay.step(-1);
    const [first = 0, second = Infinity] = t.changeCalls.map((c) => Date.parse(c.end) - Date.parse(c.start));
    expect(second).toBeLessThan(first);
    expect(t.replay.state().t?.toISOString()).toBe(at(150));
  });
});

describe('pick', () => {
  it('reads the local time in the director’s zone and asks for that frame', async () => {
    const t = setup({ moments: [], retention_start: null });
    await t.replay.load();
    t.replay.pick('2026-12-05T18:52');
    expect(t.replay.state().t?.toISOString()).toBe('2026-12-05T23:52:00.000Z');
    expect(t.frames.map((f) => f.args)).toEqual([['delivery', '2026-12-05T23:52:00.000Z']]);
  });

  it('refuses a time outside the last 30 days without asking', async () => {
    const t = setup({ moments: [], retention_start: null });
    await t.replay.load();
    t.replay.pick('2026-10-01T09:00');
    t.replay.pick('2026-12-20T09:00');
    t.replay.pick('');
    expect(t.frames).toHaveLength(0);
    expect(t.replay.state().error).toMatch(/last 30 days/);
  });
});

describe('refresh', () => {
  it('draws the current instant again without reloading the moments', async () => {
    const t = setup();
    await t.replay.load();
    t.frame(0).resolve(t.shot('before the save'));
    await t.flush();
    t.replay.refresh();
    expect(t.frames.map((f) => f.args)).toEqual([['delivery', MOMENT.start], ['delivery', MOMENT.start]]);
    expect(t.replay.state().busy).toBe(true);
    expect(t.replay.state().frame).toBeTruthy();
    expect(t.momentsCalls()).toBe(1); // the load, and no second one
  });

  it('does nothing before an instant is chosen', async () => {
    const t = setup({ moments: [], retention_start: null });
    await t.replay.load();
    t.replay.refresh();
    expect(t.frames).toHaveLength(0);
  });
});

describe('after dispose', () => {
  it('a slow moments load for a card that was left changes nothing and asks for nothing', async () => {
    let release!: () => void;
    const t = setup(undefined, [], new Promise<void>((r) => { release = r; }));
    const loading = t.replay.load();
    const seen = t.states.length;
    t.replay.dispose();
    release();
    await loading;
    expect(t.states).toHaveLength(seen);
    expect(t.frames).toHaveLength(0);
    expect(t.replay.state().loaded).toBe(false);
  });

  it('ignores scrubs, steps and picks', async () => {
    const t = setup();
    await t.replay.load();
    t.replay.dispose();
    const seen = t.states.length;
    t.replay.scrub(new Date(Date.parse(MOMENT.start) + MIN));
    t.replay.pick('2026-12-05T18:52');
    await t.replay.step(1);
    t.replay.refresh();
    expect(t.timers.pending.size).toBe(0);
    expect(t.states).toHaveLength(seen);
    expect(t.frames).toHaveLength(1);
  });
});

describe('pickerBounds', () => {
  it('rounds the earliest time up and the latest down to the minute, so the input never offers a time pick() refuses', async () => {
    const t = setup({ moments: [], retention_start: null });
    await t.replay.load();
    const { min, max } = t.replay.pickerBounds();
    expect(min.getTime() % MIN).toBe(0);
    expect(max.getTime() % MIN).toBe(0);
    expect(min.getTime()).toBeGreaterThanOrEqual(t.replay.range().min.getTime());
    expect(max.getTime()).toBeLessThanOrEqual(t.replay.range().max.getTime());
    t.replay.pick(toZonedLocal(min, TZ));
    t.replay.pick(toZonedLocal(max, TZ));
    expect(t.replay.state().error).toBeNull();
    expect(t.frames).toHaveLength(2);
  });
});

describe('dispose', () => {
  it('cancels the pending scrub and the request in flight', async () => {
    const t = setup();
    await t.replay.load();
    t.replay.scrub(new Date(Date.parse(MOMENT.start) + MIN));
    t.replay.dispose();
    expect(t.timers.pending.size).toBe(0);
    expect(t.frame(0).signal?.aborted).toBe(true);
  });
});
