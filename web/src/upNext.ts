// The dashboard's Up next rows: every enabled rule in priority order, with when it plays.
import type { Rule, Status, TriggerType } from './api';
import { dayOffset, fmtDay, fmtTime } from './format';
import { playingSummary } from './atvModel';
import { CALENDARS_WAIT, isAgenda, needsHa } from './needsHa';
import { clock12, hoursText, inHours, triggerSummary } from './ruleText';
import { appNamesOf, appleTvOf, dismissedToday, playerName, sourceName, type DashContext } from './dashContext';

export interface UpNextRow {
  readonly ruleId: string;
  readonly name: string;
  readonly source: string;
  readonly trigger: TriggerType;
  /** Trigger summary plus active hours. */
  readonly sub: string;
  readonly when: string;
  readonly whenSub: string;
  readonly tone: '' | 'live' | 'wait' | 'error';
  readonly dim: boolean;
  readonly tile: '' | 'live' | 'off';
}

const dayLabel = (iso: string, c: DashContext): string => {
  const offset = dayOffset(iso, c.now, c.tz);
  return offset === 0 ? 'Today' : offset === 1 ? 'Tomorrow' : fmtDay(iso, c.tz);
};

type When = Pick<UpNextRow, 'when' | 'whenSub' | 'tone' | 'dim'>;

function sensorWhen(rule: Rule, s: Status, c: DashContext, skipped: boolean): When {
  if (skipped) return { when: 'Skipped today', whenSub: 'Back at midnight', tone: 'wait', dim: true };
  if (needsHa(rule.trigger) && s.ha !== 'connected') {
    const why = s.ha === 'disconnected' ? 'Home Assistant disconnected' : 'Home Assistant not configured';
    return { when: 'Can’t match', whenSub: why, tone: 'error', dim: false };
  }
  const h = rule.active_hours;
  const whenSub = !h ? 'Any time'
    : inHours(h, c.now.toISOString(), c.tz) ? `Until ${clock12(h.end)}` : `From ${clock12(h.start)}`;
  const when = isAgenda(rule.trigger) ? CALENDARS_WAIT : rule.trigger.type === 'ha_event' ? 'Waiting on event' : 'Waiting on sensor';
  return { when, whenSub, tone: 'wait', dim: false };
}

function nowPlayingWhen(rule: Rule, deviceId: string, c: DashContext, skipped: boolean): When {
  if (skipped) return { when: 'Skipped today', whenSub: 'Back at midnight', tone: 'wait', dim: true };
  const atv = appleTvOf(c, deviceId);
  if (atv?.status === 'needs_repair') return { when: 'Can’t match', whenSub: 'Needs re-pair', tone: 'error', dim: false };
  const h = rule.active_hours;
  if (h && !inHours(h, c.now.toISOString(), c.tz)) return { when: 'Waiting', whenSub: `From ${clock12(h.start)}`, tone: 'wait', dim: false };
  return { when: 'Waiting', whenSub: atv ? playingSummary(atv).text : '', tone: 'wait', dim: false };
}

function weatherWhen(rule: Rule, c: DashContext, skipped: boolean): When {
  if (skipped) return { when: 'Skipped today', whenSub: 'Back at midnight', tone: 'wait', dim: true };
  const h = rule.active_hours;
  if (h && !inHours(h, c.now.toISOString(), c.tz)) return { when: 'Waiting', whenSub: `From ${clock12(h.start)}`, tone: 'wait', dim: false };
  return { when: 'Waiting', whenSub: 'On the weather', tone: 'wait', dim: false };
}

function sportsWhen(rule: Rule, c: DashContext, skipped: boolean): When {
  if (skipped) return { when: 'Skipped today', whenSub: 'Back at midnight', tone: 'wait', dim: true };
  const h = rule.active_hours;
  if (h && !inHours(h, c.now.toISOString(), c.tz)) return { when: 'Waiting', whenSub: `From ${clock12(h.start)}`, tone: 'wait', dim: false };
  return { when: 'Waiting', whenSub: 'For the game', tone: 'wait', dim: false };
}

function rowWhen(rule: Rule, at: string | null, s: Status, c: DashContext): When {
  const cur = s.current;
  if (s.state === 'halted') return { when: 'Won’t run', whenSub: c.receiverManaged ? 'Until restarted' : 'Until re-paired', tone: 'wait', dim: true };
  if (s.state === 'unconfigured' || s.state === 'setup') return { when: 'Waiting for setup', whenSub: '', tone: 'wait', dim: true };
  if (cur && cur.rule_id === rule.id && s.state === 'waiting') {
    return { when: 'Waiting', whenSub: 'HomeView in use', tone: 'wait', dim: false };
  }
  if (cur && cur.rule_id === rule.id && s.state !== 'idle') {
    const since = rule.trigger.type === 'now_playing' ? 'Since' : rule.trigger.type === 'weather' ? 'Weather since'
      : rule.trigger.type === 'sports' ? 'Game on since' : isAgenda(rule.trigger) ? 'Matching since' : 'Sensor on since';
    const whenSub = cur.until_kind === 'sensor' ? `${since} ${fmtTime(cur.start, c.tz)}`
      : cur.until ? `Until ${fmtTime(cur.until, c.tz)}` : '';
    return { when: 'Playing', whenSub, tone: 'live', dim: false };
  }
  if (!s.enabled) {
    return { when: 'Rules off', whenSub: at ? `${fmtTime(at, c.tz)} when on` : '', tone: 'wait', dim: true };
  }
  const skipped = s.state === 'backoff_today' || s.skip_until !== null;
  if (rule.trigger.type === 'ha_state' || rule.trigger.type === 'ha_event') return sensorWhen(rule, s, c, skipped);
  if (rule.trigger.type === 'weather') return weatherWhen(rule, c, skipped);
  if (rule.trigger.type === 'sports') return sportsWhen(rule, c, skipped);
  if (rule.trigger.type === 'now_playing') return nowPlayingWhen(rule, rule.trigger.device_id ?? '', c, skipped);
  if (!at) return { when: '—', whenSub: 'Nothing in the next few days', tone: 'wait', dim: skipped };
  const stopped = dismissedToday(s, c)?.rule_id === rule.id ? ' · stopped today' : '';
  return { when: fmtTime(at, c.tz), whenSub: `${dayLabel(at, c)}${stopped}`, tone: '', dim: skipped };
}

export function deriveUpNext(s: Status, c: DashContext): UpNextRow[] {
  const byId = new Map(c.settings.rules.map((r) => [r.id, r]));
  return s.rules.flatMap((o) => {
    const rule = byId.get(o.rule_id);
    if (!rule) return [];
    const w = rowWhen(rule, o.at, s, c);
    const hours = rule.active_hours ? ` · ${hoursText(rule.active_hours)}` : '';
    const trig = rule.trigger;
    const subject = trig.type === 'ha_state' || trig.type === 'ha_event' ? c.entityNames[trig.entity_id]
      : trig.type === 'now_playing' ? playerName(c, trig)
        : trig.type === 'sports' ? c.teamNames?.[trig.team] : undefined;
    const apps = trig.type === 'now_playing' ? appNamesOf(c, trig.device_id ?? '') : {};
    return [{
      ruleId: o.rule_id,
      name: rule.name,
      source: sourceName(c.settings, rule.source_id),
      trigger: rule.trigger.type,
      sub: `${triggerSummary(trig, subject, apps)}${hours}`,
      ...w,
      tile: w.tone === 'live' ? 'live' : w.dim ? 'off' : '',
    }];
  });
}
