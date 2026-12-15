// What the dashboard derivations share: the context they read and small lookups.
import type { AppleTv, LastShow, Rule, RulesSettings, Status } from './api';
import { dayOffset } from './format';

export interface DashContext {
  readonly tz: string;
  readonly now: Date;
  readonly deviceName: string;
  readonly settings: RulesSettings;
  /** Friendly names of HA entities, when known. */
  readonly entityNames: Readonly<Record<string, string>>;
  /** Names of the built-in teams that sports rules follow, by entity id; absent until the lists load. */
  readonly teamNames?: Readonly<Record<string, string>>;
  /** The config file owns the receiver, so fixing it means a redeploy rather than the wizard. */
  readonly receiverManaged?: boolean;
  /** GET /api/apple-tvs, polled at the status cadence (plan N8); absent until it loads. */
  readonly appleTvs?: readonly AppleTv[];
  /** Installed app names by Apple TV id (GET …/apps), for chosen apps it hasn't been seen playing. */
  readonly installedApps?: Readonly<Record<string, Readonly<Record<string, string>>>>;
}

export const MANUAL = 'manual';
export const DISMISSALS: Readonly<Record<string, string>> = { stopped: 'Stopped', receiver_stopped: 'Dismissed', taken_over: 'Taken over' };

export const findRule = (s: RulesSettings, id: string | null | undefined): Rule | undefined =>
  s.rules.find((r) => r.id === id);
export const sourceName = (s: RulesSettings, id: string | null | undefined): string =>
  s.sources.find((src) => src.id === id)?.name ?? id ?? '—';

export const appleTvOf = (c: DashContext, id: string): AppleTv | undefined =>
  c.appleTvs?.find((d) => d.id === id);

export const appleTvName = (c: DashContext, id: string): string => appleTvOf(c, id)?.name ?? id;

/** A Now Playing trigger's player by name: the Apple TV's, or the HA media player's friendly name. */
export const playerName = (c: DashContext, k: { readonly device_id?: string; readonly entity_id?: string }): string =>
  (k.entity_id !== undefined ? c.entityNames[k.entity_id] ?? k.entity_id : appleTvName(c, k.device_id ?? ''));

/** Names for an Apple TV's apps: its installed list when loaded, then what it's been seen playing. */
export const appNamesOf = (c: DashContext, id: string): Readonly<Record<string, string>> => ({
  ...c.installedApps?.[id],
  ...Object.fromEntries((appleTvOf(c, id)?.recent_apps ?? []).map((a) => [a.bundle_id, a.name])),
});

/** The rule a dismissal today put to sleep, if no show has run since. */
export function dismissedToday(s: Status, c: DashContext): LastShow | null {
  const show = s.last_show;
  if (!show || !show.rule_id || show.rule_id === MANUAL || !(show.reason in DISMISSALS)) return null;
  return dayOffset(show.ended_at, c.now, c.tz) === 0 ? show : null;
}
