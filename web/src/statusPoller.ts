// Polls the director's status and says when what's on screen is no longer current.
import type { Status } from './api';

/** Failed polls in a row before the last status is called stale: one dropped request is not an outage. */
export const STALE_AFTER_FAILURES = 3;

export interface StatusSnapshot {
  readonly status: Status | null;
  readonly error: string | null;
  /** When the shown status was fetched (epoch ms), once it is stale; null while it is current or absent. */
  readonly staleSince: number | null;
}

export interface StatusPolling {
  readonly load: () => Promise<Status>;
  readonly publish: (snapshot: StatusSnapshot) => void;
  readonly intervalMs: number;
  readonly isVisible: () => boolean;
}

export interface StatusPoller {
  readonly refresh: () => Promise<void>;
  readonly stop: () => void;
}

export function startStatusPolling({ load, publish, intervalMs, isVisible }: StatusPolling): StatusPoller {
  let status: Status | null = null;
  let loadedAt = 0;
  let failures = 0;
  let stopped = false;

  const refresh = async () => {
    let error: string | null = null;
    try {
      status = await load();
      loadedAt = Date.now();
      failures = 0;
    } catch (e) {
      failures += 1;
      error = e instanceof Error ? e.message : String(e);
    }
    const stale = status !== null && failures >= STALE_AFTER_FAILURES;
    if (!stopped) publish({ status, error, staleSince: stale ? loadedAt : null });
  };

  void refresh();
  const id = setInterval(() => {
    if (isVisible()) void refresh();
  }, intervalMs);
  return {
    refresh,
    stop: () => {
      stopped = true;
      clearInterval(id);
    },
  };
}
