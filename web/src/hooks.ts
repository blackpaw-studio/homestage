import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import type { Api, AppleTv, AppleTvList, HaEntity, HaLink, ReceiverInfo, Rule, RulesSettingsResponse } from './api';
import { loadTeamNames, sportsTeamEntities, type TeamNames } from './sportsNames';
import { startStatusPolling, type StatusPoller, type StatusSnapshot } from './statusPoller';
import { entitiesOf, mergeNewest, type EntityCache } from './entityCache';

export const STATUS_POLL_MS = 5_000;
export const SNAPSHOT_FRESH_MS = 30_000;

const messageOf = (e: unknown): string => (e instanceof Error ? e.message : String(e));

/** A clock that ticks while the tab is visible. */
export function useNow(intervalMs = STATUS_POLL_MS): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);
  return now;
}

export interface StatusState extends StatusSnapshot {
  readonly refresh: () => Promise<void>;
}

/** Polls /api/status while the tab is visible, and on demand after control actions. */
export function useStatus(api: Api): StatusState {
  const [snapshot, setSnapshot] = useState<StatusSnapshot>({ status: null, error: null, staleSince: null });
  const poller = useRef<StatusPoller | null>(null);
  const refresh = useCallback(async () => poller.current?.refresh(), []);

  useEffect(() => {
    const polling = startStatusPolling({
      load: api.getStatus, publish: setSnapshot, intervalMs: STATUS_POLL_MS,
      isVisible: () => document.visibilityState === 'visible',
    });
    poller.current = polling;
    const onVisible = () => {
      if (document.visibilityState === 'visible') void polling.refresh();
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      polling.stop();
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [api]);

  return { ...snapshot, refresh };
}

export interface SettingsState {
  readonly data: RulesSettingsResponse | null;
  readonly error: string | null;
  readonly replace: (next: RulesSettingsResponse) => void;
  readonly reload: () => Promise<void>;
}

export function useRulesSettings(api: Api): SettingsState {
  const [data, setData] = useState<RulesSettingsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(async () => {
    try {
      setData(await api.getRulesSettings());
      setError(null);
    } catch (e) {
      setError(messageOf(e));
    }
  }, [api]);
  useEffect(() => {
    void reload();
  }, [reload]);
  return { data, error, replace: setData, reload };
}

/** Friendly names and states of the HA entities the rules use, looked up once each. */
export function useEntities(api: Api, ids: readonly string[], ha: HaLink | undefined): Readonly<Record<string, HaEntity>> {
  const [found, setFound] = useState<Readonly<Record<string, HaEntity>>>({});
  const asked = useRef(new Set<string>());
  const key = [...ids].sort().join(' ');
  useEffect(() => {
    if (ha !== 'connected') return;
    for (const id of key ? key.split(' ') : []) {
      if (asked.current.has(id)) continue;
      asked.current.add(id);
      api.haEntities(id)
        .then((list) => {
          const hit = list.find((e) => e.entity_id === id);
          if (hit) setFound((prev) => ({ ...prev, [id]: hit }));
        })
        .catch(() => asked.current.delete(id));
    }
  }, [api, key, ha]);
  return found;
}

/** Width of an element in CSS pixels, kept current with a ResizeObserver. */
export function useElementWidth<T extends HTMLElement>(): [(el: T | null) => void, number] {
  const [el, setEl] = useState<T | null>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    if (!el) return;
    setWidth(el.clientWidth);
    const observer = new ResizeObserver(() => setWidth(el.clientWidth));
    observer.observe(el);
    return () => observer.disconnect();
  }, [el]);
  return [setEl, width];
}

/** How often the card editor re-reads the entities its readouts show; matches the preview's refresh. */
export const LIVE_ENTITIES_MS = 10_000;

/**
 * Names, states and attribute names of `ids`, re-read whenever `version` changes (each save) and
 * every LIVE_ENTITIES_MS, so field readouts stay in step with the preview. `record` stores a picked
 * entity at once; the next refresh replaces it with Home Assistant's current copy.
 */
export function useLiveEntities(api: Api, ids: readonly string[], ha: HaLink | undefined, version: number) {
  const [cache, setCache] = useState<EntityCache>({});
  const [tick, setTick] = useState(0);
  const key = [...ids].sort().join(' ');
  useEffect(() => {
    if (ha !== 'connected' || !key) return;
    const ctl = new AbortController();
    const at = Date.now();
    for (const id of key.split(' ')) {
      api.haEntities(id, ctl.signal)
        .then((list) => {
          const hit = list.find((e) => e.entity_id === id);
          if (hit && !ctl.signal.aborted) setCache((prev) => mergeNewest(prev, { [id]: { entity: hit, at } }));
        })
        .catch(() => undefined); // the next refresh tries again
    }
    return () => ctl.abort();
  }, [api, key, ha, version, tick]);
  useEffect(() => {
    if (ha !== 'connected' || !key) return;
    const timer = setInterval(() => setTick((t) => t + 1), LIVE_ENTITIES_MS);
    return () => clearInterval(timer);
  }, [ha, key]);
  const record = useCallback((entity: HaEntity) => {
    setCache((prev) => mergeNewest(prev, { [entity.entity_id]: { entity, at: Date.now() } }));
  }, []);
  return { entities: entitiesOf(cache), record };
}

export interface ReceiverState {
  readonly receiver: ReceiverInfo | null;
  readonly reload: () => Promise<void>;
}

/** GET /api/receiver, reloaded on demand (after the wizard commits) and when the status says it changed. */
export function useReceiver(api: Api, receiverStatus: string | undefined): ReceiverState {
  const [receiver, setReceiver] = useState<ReceiverInfo | null>(null);
  const reload = useCallback(async () => {
    try {
      setReceiver(await api.getReceiver());
    } catch {
      // The status poll reports a director that can't be reached; keep what we had.
    }
  }, [api]);
  useEffect(() => {
    void reload();
  }, [reload, receiverStatus]);
  return { receiver, reload };
}

export interface AppleTvsState {
  /** Null until the first answer. */
  readonly list: AppleTvList | null;
  readonly reload: () => Promise<void>;
}

/** GET /api/apple-tvs at the status cadence while the tab is visible (plan N8), and on demand. */
export function useAppleTvs(api: Api): AppleTvsState {
  const [list, setList] = useState<AppleTvList | null>(null);
  const reload = useCallback(async () => {
    try {
      setList(await api.listAppleTvs());
    } catch {
      // The status poll reports a director that can't be reached; keep what we had.
    }
  }, [api]);
  useEffect(() => {
    void reload();
    const tick = () => {
      if (document.visibilityState === 'visible') void reload();
    };
    const id = setInterval(tick, STATUS_POLL_MS);
    document.addEventListener('visibilitychange', tick);
    return () => {
      clearInterval(id);
      document.removeEventListener('visibilitychange', tick);
    };
  }, [reload]);
  return { list, reload };
}

type AppNamesByDevice = Readonly<Record<string, Readonly<Record<string, string>>>>;

/** Apple TVs (with the app list paired) whose rules choose an app they haven't been seen playing,
 * as a stable key: "id id". */
function devicesNeedingNames(rules: readonly Rule[], devices: readonly AppleTv[]): string {
  const ids = rules.flatMap((r) => {
    const t = r.trigger;
    if (t.type !== 'now_playing' || t.apps.length === 0) return [];
    const atv = devices.find((d) => d.id === t.device_id);
    const seen = new Set(atv?.recent_apps.map((a) => a.bundle_id));
    return atv?.paired.companion && t.apps.some((id) => !seen.has(id)) ? [atv.id] : [];
  });
  return [...new Set(ids)].sort().join(' ');
}

/** Names of the teams the rules' sports triggers follow; empty until the lists load, and for a league whose list fails. */
export function useTeamNames(api: Api, rules: readonly Rule[]): TeamNames {
  const wanted = sportsTeamEntities(rules).join(' ');
  const [names, setNames] = useState<TeamNames>({});
  useEffect(() => {
    const abort = new AbortController();
    loadTeamNames(api, wanted === '' ? [] : wanted.split(' '), abort.signal).then((n) => {
      if (!abort.signal.aborted) setNames(n);
    });
    return () => abort.abort();
  }, [api, wanted]);
  return names;
}

/** Installed app names for the Dashboard's Now Playing lines, loaded once per Apple TV that needs
 * them (GET …/apps serves the director's cached list). */
export function useInstalledAppNames(api: Api, rules: readonly Rule[], devices: readonly AppleTv[]): AppNamesByDevice {
  const wanted = devicesNeedingNames(rules, devices);
  const [names, setNames] = useState<AppNamesByDevice>({});
  useEffect(() => {
    if (!wanted) return undefined;
    let live = true;
    for (const id of wanted.split(' ')) {
      api.appleTvApps(id).then(
        (apps) => live && setNames((n) => ({ ...n, [id]: Object.fromEntries(apps.map((a) => [a.bundle_id, a.name])) })),
        () => undefined, // without the list, the lines show the bundle id; nothing else depends on it
      );
    }
    return () => {
      live = false;
    };
  }, [api, wanted]);
  return names;
}
