import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Status } from './api';
import { STALE_AFTER_FAILURES, startStatusPolling, type StatusSnapshot } from './statusPoller';

const POLL_MS = 1_000;
const STATUS = { version: '1' } as Status;

describe('status polling', () => {
  beforeEach(() => void vi.useFakeTimers({ now: 0 }));
  afterEach(() => void vi.useRealTimers());

  async function setup() {
    let up = true;
    let last: StatusSnapshot = { status: null, error: null, staleSince: null };
    const poller = startStatusPolling({
      load: async () => {
        if (!up) throw new Error('unreachable');
        return STATUS;
      },
      publish: (s) => { last = s; },
      intervalMs: POLL_MS,
      isVisible: () => true,
    });
    await vi.advanceTimersByTimeAsync(0);
    return { poller, last: () => last, setUp: (v: boolean) => { up = v; } };
  }
  const polls = (n: number) => vi.advanceTimersByTimeAsync(n * POLL_MS);

  it('calls the data stale only after several failures in a row, dated from the last success', async () => {
    const t = await setup();
    t.setUp(false);
    await polls(STALE_AFTER_FAILURES - 1);
    expect(t.last().staleSince).toBeNull();
    await polls(1);
    expect(t.last()).toMatchObject({ status: STATUS, error: 'unreachable', staleSince: 0 });
    t.poller.stop();
  });

  it('clears on recovery and starts counting again', async () => {
    const t = await setup();
    t.setUp(false);
    await polls(STALE_AFTER_FAILURES);
    t.setUp(true);
    await polls(1);
    expect(t.last()).toMatchObject({ error: null, staleSince: null });
    t.setUp(false);
    await polls(1);
    expect(t.last().staleSince).toBeNull();
    t.poller.stop();
  });

  it('is never stale before the first status', async () => {
    let last: StatusSnapshot | null = null;
    const poller = startStatusPolling({
      load: async () => { throw new Error('unreachable'); },
      publish: (s) => { last = s; }, intervalMs: POLL_MS, isVisible: () => true,
    });
    await polls(STALE_AFTER_FAILURES + 1);
    expect(last).toMatchObject({ status: null, error: 'unreachable', staleSince: null });
    poller.stop();
  });
});
