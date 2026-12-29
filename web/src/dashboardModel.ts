// Pure derivation of everything the v3 dashboard shows").
import type { CurrentShow, LastShow, NowPlayingTrigger, Rule, SportsTrigger, Status, TriggerType, WeatherTrigger } from './api';
import { dashboardLines } from './atvModel';
import { dayOffset, fmtAtDay, fmtDay, fmtFromNow, fmtTime, fmtWhen } from './format';
import { CALENDARS_WAIT, isAgenda, needsHa } from './needsHa';
import { SEVERITY_NAME, appsText, clock12, inHours, matchPhrase, possessive, sportsTeamLabel } from './ruleText';
import {
  DISMISSALS, MANUAL, appNamesOf, appleTvOf, dismissedToday, findRule, playerName, sourceName, type DashContext,
} from './dashContext';
import { deriveUpNext, type UpNextRow } from './upNext';

export type { DashContext } from './dashContext';

export type PillTone = 'neutral' | 'live' | 'busy' | 'red';
export interface PillView { readonly text: string; readonly tone: PillTone }

/** "lead → source"; `trigger` picks the icon (null: none). */
export interface RouteView { readonly lead: string; readonly source: string; readonly trigger: TriggerType | 'manual' | null }

export interface DashboardView {
  readonly hero: { readonly sourceId: string | null; readonly live: boolean; readonly pill: PillView; readonly sub: string };
  readonly pill: PillView;
  readonly headline: { readonly kind: 'text'; readonly text: string } | { readonly kind: 'route'; readonly route: RouteView };
  readonly until: { readonly text: string; readonly small: string | null } | null;
  /** A quiet route under a text headline. */
  readonly line: RouteView | null;
  readonly meta: string;
  readonly metaLinksToSettings: boolean;
  /** `repair`: show a Re-pair button (the receiver is set up in the app, not the config file). */
  readonly notice: { readonly tone: 'error'; readonly title: string; readonly body: string; readonly repair?: boolean } | null;
  readonly controls: {
    readonly play: boolean; readonly playPrimary: boolean;
    /** Why Play now is off when the cause is setup (shown beside it); null otherwise. */
    readonly playBlockedReason: string | null;
    readonly stop: boolean; readonly stopPrimary: boolean; readonly skip: boolean;
  };
  readonly upNext: readonly UpNextRow[];
  readonly details: {
    readonly last: { readonly when: string; readonly route: RouteView | null; readonly what: string; readonly code: string | null };
    readonly ha: { readonly text: string; readonly tone: 'ok' | 'error' | 'off' };
    /** "Apple TV" (or "Apple TVs") under Home Assistant; key null without devices. */
    readonly appleTvs: ReturnType<typeof dashboardLines>;
    readonly rules: string;
  };
}

const LAST_SHOW_TEXT: Readonly<Record<string, string>> = {
  window_closed: 'Ended at window close',
  stopped: 'Stopped from here',
  receiver_stopped: 'Dismissed on the HomeView',
  taken_over: 'Another device took over',
  connection_lost: 'Source stream dropped',
  stuck_paused: 'Stayed paused',
  released: 'Waited while something else used the HomeView',
  error: 'Something went wrong',
};
const QUIET_CODES = new Set(['window_closed', 'stopped', 'released']);
const HOMEVIEW_IN_USE = 'Something else is using the HomeView';

const PILL = {
  idle: { text: 'Idle', tone: 'neutral' },
  notShowing: { text: 'Not showing', tone: 'neutral' },
} as const satisfies Record<string, PillView>;

const capitalize = (s: string) => (s ? `${s[0]?.toUpperCase()}${s.slice(1)}` : s);

/** Today: "4:43 PM"; another day: "tomorrow at 12:30 AM". */
const clockOrDay = (iso: string, c: DashContext) =>
  dayOffset(iso, c.now, c.tz) === 0 ? fmtTime(iso, c.tz) : fmtAtDay(iso, c.now, c.tz);

function routeOfRule(rule: Rule | undefined, ruleId: string, c: DashContext, withIcon = true): RouteView {
  if (ruleId === MANUAL || !rule) {
    return { lead: ruleId === MANUAL ? 'Play now' : ruleId, source: '—', trigger: withIcon && ruleId === MANUAL ? 'manual' : null };
  }
  return { lead: rule.name, source: sourceName(c.settings, rule.source_id), trigger: withIcon ? rule.trigger.type : null };
}

const routeOfCurrent = (cur: CurrentShow, c: DashContext): RouteView => ({
  lead: cur.rule_name,
  source: cur.source_name,
  trigger: cur.rule_id === MANUAL ? 'manual' : findRule(c.settings, cur.rule_id)?.trigger.type ?? null,
});

/** A rule that waits on Home Assistant. */
const isHaRule = (rule: Rule | undefined): boolean => rule !== undefined && needsHa(rule.trigger);

const entityOf = (rule: Rule | undefined, c: DashContext): string =>
  rule?.trigger.type === 'ha_state' || rule?.trigger.type === 'ha_event' ? c.entityNames[rule.trigger.entity_id] ?? rule.trigger.entity_id : 'the sensor';

/** "New York Knicks’ game": the team's name once its list has loaded, else its league and id. */
const gameOf = (t: SportsTrigger, c: DashContext): string => `${possessive(sportsTeamLabel(t, c.teamNames?.[t.team]))} game`;

function untilView(cur: CurrentShow, c: DashContext): DashboardView['until'] {
  const rule = findRule(c.settings, cur.rule_id);
  if (cur.until_kind === 'sensor' && rule?.trigger.type === 'now_playing') {
    const cap = cur.max_until ? ` · ${clockOrDay(cur.max_until, c)} at the latest` : '';
    return { text: 'While it plays', small: `· then ${rule.trigger.hold_after_min} min after it pauses or stops${cap}` };
  }
  if (cur.until_kind === 'sensor' && rule?.trigger.type === 'ha_state') {
    if (isAgenda(rule.trigger)) {
      const cap = cur.max_until ? ` · ${clockOrDay(cur.max_until, c)} at the latest` : '';
      const hold = rule.trigger.hold_after_min;
      return { text: 'While the agenda matches', small: hold > 0 ? `· then ${hold} min hold${cap}` : cap.trim() || null };
    }
    const cap = cur.max_until ? `· ${clockOrDay(cur.max_until, c)} at the latest` : null;
    return { text: `Until it’s quiet for ${rule.trigger.hold_after_min} min`, small: cap };
  }
  if (cur.until_kind === 'sensor' && rule?.trigger.type === 'sports') {
    return { text: 'While the game is live', small: cur.max_until ? `· ${clockOrDay(cur.max_until, c)} at the latest` : null };
  }
  if (cur.until_kind === 'sensor' && rule?.trigger.type === 'weather') {
    const cap = cur.max_until ? ` · ${clockOrDay(cur.max_until, c)} at the latest` : '';
    return {
      text: rule.trigger.condition === 'alert' ? 'Until the alert ends' : 'Until the rain stops',
      small: rule.trigger.hold_after_min > 0 ? `· then ${rule.trigger.hold_after_min} min hold${cap}` : cap.trim() || null,
    };
  }
  return cur.until ? { text: `Until ${clockOrDay(cur.until, c)}`, small: null } : null;
}

function lastShow(s: Status, c: DashContext): DashboardView['details']['last'] {
  if (s.state === 'halted') {
    const what = s.error === RESTORE_FAILED ? 'Setup ended without a working receiver' : s.error ?? 'Pairing rejected';
    return { when: s.error_at ? fmtWhen(s.error_at, c.now, c.tz) : 'Today', route: null, what, code: null };
  }
  const show: LastShow | null = s.last_show;
  if (!show) return { when: '—', route: null, what: 'No shows yet', code: null };
  const route = show.rule_id
    ? { ...routeOfRule(findRule(c.settings, show.rule_id), show.rule_id, c, false), source: sourceName(c.settings, show.source_id) }
    : null;
  return {
    when: fmtWhen(show.ended_at, c.now, c.tz),
    route,
    what: LAST_SHOW_TEXT[show.reason] ?? show.reason,
    code: QUIET_CODES.has(show.reason) ? null : show.reason,
  };
}

const HA_DETAIL: Readonly<Record<Status['ha'], DashboardView['details']['ha']>> = {
  connected: { text: 'Connected', tone: 'ok' },
  disconnected: { text: 'Disconnected', tone: 'error' },
  unconfigured: { text: 'Not configured', tone: 'off' },
};

/** Whether a rule waits on something outside: an HA rule while HA is connected, an agenda rule, or a
 * Now Playing rule whose Apple TV can still match. */
function canWait(r: Rule, s: Status, c: DashContext): boolean {
  if (needsHa(r.trigger)) return s.ha === 'connected';
  if (isAgenda(r.trigger)) return true;
  if (r.trigger.type === 'weather') {
    return r.trigger.condition === 'alert' ? s.weather.alerts !== 'not_covered' : s.weather.rain === 'ok';
  }
  if (r.trigger.type === 'sports') return true;
  return r.trigger.type === 'now_playing' && appleTvOf(c, r.trigger.device_id ?? '')?.status !== 'needs_repair';
}

/** The first enabled sensor or Now Playing rule that could start now. */
function armedSensor(s: Status, c: DashContext): Rule | undefined {
  const ids = new Set(s.rules.map((r) => r.rule_id));
  return c.settings.rules.find((r) =>
    ids.has(r.id ?? '') && canWait(r, s, c) && inHours(r.active_hours, c.now.toISOString(), c.tz));
}

/** " in Apple TV+, Disney+ or Plex", or nothing for any app. */
const appsIn = (t: NowPlayingTrigger, c: DashContext): string =>
  (t.apps.length ? ` in ${appsText(t.apps, appNamesOf(c, t.device_id ?? ''))}` : '');

const nextTimed = (s: Status) => (s.next?.at ? s.next : null);

function weatherWhen(t: WeatherTrigger): string {
  if (t.condition === 'alert') {
    const name = SEVERITY_NAME[t.min_severity];
    return t.min_severity === 'extreme' ? `an ${name} alert is issued` : `a ${name}-or-worse alert is issued`;
  }
  return t.condition === 'raining' ? 'it starts raining' : `rain is due within ${t.within_min} min`;
}

function sensorWhen(rule: Rule, c: DashContext): string {
  if (rule.trigger.type === 'weather') return weatherWhen(rule.trigger);
  if (rule.trigger.type === 'ha_state' && isAgenda(rule.trigger)) {
    const m = rule.trigger.match;
    return 'above' in m && m.above === 0 ? 'there’s an event left today' : 'today’s events match';
  }
  if (rule.trigger.type === 'sports') return `${gameOf(rule.trigger, c)} goes live`;
  if (rule.trigger.type === 'ha_event') {
    const types = rule.trigger.event_types?.join(', ');
    return rule.trigger.entity_id.startsWith('binary_sensor.') ? 'the sensor turns on' : types ? `it reports ${types}` : 'the event fires';
  }
  if (rule.trigger.type !== 'ha_state') return '';
  const m = rule.trigger.match;
  if ('equals' in m) return m.equals === 'on' ? 'the sensor turns on' : `it’s ${m.equals}`;
  if ('any_of' in m) return `it’s ${matchPhrase(m)}`;
  return 'above' in m ? `it goes above ${m.above}` : `it drops below ${m.below}`;
}

interface Body {
  readonly pill: PillView;
  readonly headline: DashboardView['headline'];
  readonly until: DashboardView['until'];
  readonly line: RouteView | null;
  readonly meta: string;
  readonly metaLinksToSettings?: boolean;
  readonly notice?: DashboardView['notice'];
  readonly heroSub: string;
  readonly heroSource: string | null;
}

const text = (t: string) => ({ kind: 'text', text: t }) as const;

function idleBody(s: Status, c: DashContext): Body {
  const timed = nextTimed(s);
  const timedRule = findRule(c.settings, timed?.rule_id);
  const timedPhrase = timed?.at ? `${timed.rule_name} ${fmtAtDay(timed.at, c.now, c.tz)}` : null;
  const dismissed = dismissedToday(s, c);
  const haDown = s.ha === 'disconnected' && s.rules.some((r) => isHaRule(findRule(c.settings, r.rule_id)));
  const rainRules = c.settings.rules.filter((r) => r.enabled && r.trigger.type === 'weather' && r.trigger.condition !== 'alert');
  const rainDown = s.weather.rain !== 'ok' && s.rules.some((r) => rainRules.some((x) => x.id === r.rule_id));
  const notice = haDown ? {
    tone: 'error' as const,
    title: 'Home Assistant is disconnected',
    body: `${c.settings.rules.filter((r) => r.enabled && isHaRule(r)).map((r) => r.name).join(', ')} can’t start until it reconnects. The director retries on its own.`,
  } : rainDown ? {
    tone: 'error' as const,
    title: 'No rain data right now',
    body: `${rainRules.map((r) => r.name).join(', ')} can’t start until the rain forecast is back. The director retries on its own.`,
  } : null;
  if (dismissed) {
    const rule = findRule(c.settings, dismissed.rule_id);
    const back = s.rules.find((r) => r.rule_id === dismissed.rule_id)?.at;
    return {
      pill: PILL.idle, headline: text(`${DISMISSALS[dismissed.reason]} at ${fmtTime(dismissed.ended_at, c.tz)}`),
      until: null, line: routeOfRule(rule, dismissed.rule_id ?? '', c),
      meta: `${rule?.name ?? 'This rule'} won’t start again until ${back ? fmtAtDay(back, c.now, c.tz) : 'its next window'}. Other rules can still play.`,
      notice, heroSub: `${rule?.name ?? 'The rule'} stopped for today`, heroSource: rule?.source_id ?? null,
    };
  }
  const armed = armedSensor(s, c);
  if (armed) {
    const until = armed.active_hours ? `, until ${clock12(armed.active_hours.end)}` : '';
    if (armed.trigger.type === 'now_playing') {
      const device = playerName(c, armed.trigger);
      return {
        pill: PILL.idle, headline: text(`Waiting on ${device}`), until: null, line: routeOfRule(armed, armed.id ?? '', c),
        meta: `Shows when it plays${appsIn(armed.trigger, c)}${until}.${timedPhrase ? ` After that, ${timedPhrase}.` : ''}`,
        // The hero shows the next timed show while it waits (the idle mockup); with none, its own source.
        notice, ...(timedPhrase && timedRule
          ? { heroSub: `Next: ${timedPhrase}`, heroSource: timedRule.source_id }
          : { heroSub: `Waiting on ${device}`, heroSource: armed.source_id }),
      };
    }
    const weather = armed.trigger.type === 'weather';
    const sports = armed.trigger.type === 'sports';
    const agenda = isAgenda(armed.trigger);
    return {
      pill: PILL.idle, headline: text(sports ? 'Waiting for the game' : agenda ? CALENDARS_WAIT : `Waiting on ${weather ? 'the weather' : entityOf(armed, c)}`), until: null, line: routeOfRule(armed, armed.id ?? '', c),
      meta: `Plays when ${sensorWhen(armed, c)}${until}.${timedPhrase ? ` After that, ${timedPhrase}.` : ''}`,
      notice, heroSub: sports ? 'Waiting for the game' : weather ? 'Waiting on the weather' : agenda ? CALENDARS_WAIT : 'Waiting on sensor', heroSource: armed.source_id,
    };
  }
  if (timed?.at && timedRule) {
    const today = dayOffset(timed.at, c.now, c.tz) === 0;
    const trig = timedRule.trigger;
    const lead = trig.type === 'sun' && trig.event === 'sunset' && trig.start_offset_min !== 0
      ? `${Math.abs(trig.start_offset_min)} minutes ${trig.start_offset_min < 0 ? 'before' : 'after'} sunset, ` : '';
    return {
      pill: PILL.idle, headline: text(`Next show ${fmtAtDay(timed.at, c.now, c.tz)}`), until: null,
      line: routeOfRule(timedRule, timed.rule_id, c),
      meta: today ? capitalize(`${lead}${fmtFromNow(timed.at, c.now)}.`) : '',
      notice, heroSub: `Next: ${timedPhrase}`, heroSource: timedRule.source_id,
    };
  }
  return {
    pill: PILL.idle, headline: text('No shows coming up'), until: null, line: null,
    meta: 'No rule can start in the next few days. Play now still works.', notice, heroSub: 'Nothing scheduled', heroSource: null,
  };
}

function activeBody(s: Status, cur: CurrentShow, c: DashContext): Body {
  const route = routeOfCurrent(cur, c);
  const rule = findRule(c.settings, cur.rule_id);
  const base = { headline: { kind: 'route', route } as const, line: null, heroSource: cur.source_id };
  if (s.state === 'starting') {
    return { ...base, pill: { text: 'Starting', tone: 'busy' }, until: { text: `Connecting to ${c.deviceName}…`, small: null },
      meta: 'Warming up the stream; this usually takes 10–20 seconds.', heroSub: `Connecting to ${c.deviceName}…` };
  }
  if (s.state === 'waiting') {
    return { ...base, pill: { text: 'Waiting', tone: 'busy' }, until: { text: HOMEVIEW_IN_USE, small: null },
      meta: 'HomeStage is waiting for it to finish, such as a call, then shows whatever is due. Play now takes the screen right away.',
      heroSub: HOMEVIEW_IN_USE };
  }
  if (s.state === 'retrying') {
    const at = s.retry_at ? fmtTime(s.retry_at, c.tz) : null;
    const drop = s.last_show?.reason === 'connection_lost' ? ` dropped at ${fmtTime(s.last_show.ended_at, c.tz)}` : ' dropped';
    const n = c.settings.retry_count;
    const after = cur.rule_id === MANUAL ? 'Play now ends.' : `${cur.rule_name} sits out the rest of this window and the next matching rule can play.`;
    return { ...base, pill: { text: 'Retrying', tone: 'busy' }, until: { text: at ? `Retrying at ${at}` : 'Retrying soon', small: null },
      meta: `${cur.source_name}${drop}. This is retry ${s.retry_attempt} of ${n}. If all ${n} fail, ${after}`,
      heroSub: at ? `Retrying at ${at}` : 'Retrying soon' };
  }
  const until = untilView(cur, c);
  const started = s.session_started_at ?? cur.start;
  const retries = s.retry_attempt;
  const meta = cur.until_kind === 'manual'
    ? `Started from here at ${fmtTime(cur.start, c.tz)}. It plays above every rule for 60 minutes, or until you stop it.`
    : cur.until_kind === 'rotation' ? rotationMeta(cur, c)
    : cur.until_kind === 'sensor' || cur.until_kind === 'hold'
      ? heldMeta(cur, rule, c)
      : `Started at ${fmtTime(started, c.tz)} · ${retries > 0 ? `after ${retries} ${retries === 1 ? 'retry' : 'retries'}` : 'no retries needed'}`;
  const heroSub = cur.until_kind === 'sensor'
    ? `${cur.rule_name} · ${rule?.trigger.type === 'now_playing' ? 'while it plays' : rule?.trigger.type === 'weather' ? 'while the weather matches'
      : rule?.trigger.type === 'sports' ? 'while the game is live'
        : rule && isAgenda(rule.trigger) ? 'while the agenda matches' : 'while the sensor is on'}`
    : cur.until_kind === 'rotation' && cur.rotation
      ? `${cur.rule_name} · rotating, ${cur.rotation.index} of ${cur.rotation.count}`
    : `${cur.rule_name}${cur.until ? ` · until ${clockOrDay(cur.until, c)}` : ''}`;
  return { ...base, pill: { text: 'Playing', tone: 'live' }, until, meta, heroSub };
}

const MINUTE_MS = 60_000;
/** Under two minutes left, the rotation countdown counts seconds. */
const SECONDS_BELOW_MS = 2 * MINUTE_MS;

/** "Rotating · 2 of 3 · next: Skycam in 3 min": where the rotation stands while rotate rules take turns. */
function rotationMeta(cur: CurrentShow, c: DashContext): string {
  const r = cur.rotation;
  if (!r) return '';
  const next = findRule(c.settings, r.next_rule_id)?.name ?? r.next_rule_id;
  const ms = new Date(r.slot_ends_at).getTime() - c.now.getTime();
  const left = ms < SECONDS_BELOW_MS ? `${Math.max(1, Math.ceil(ms / 1000))} s` : `${Math.round(ms / MINUTE_MS)} min`;
  return `Rotating · ${r.index} of ${r.count} · next: ${next} in ${left}`;
}

/** "Living Room Apple TV started Severance in Apple TV+ at 8:51 PM." */
function startedPlaying(t: NowPlayingTrigger, at: string, c: DashContext): string {
  const device = playerName(c, t);
  const np = t.device_id !== undefined ? appleTvOf(c, t.device_id)?.now_playing : undefined;
  const what = np?.series || np?.title || 'playing';
  const app = np?.app_name || np?.app_id;
  return `${device} started ${what}${app ? ` in ${app}` : ''} at ${fmtTime(at, c.tz)}.`;
}

/** While a sensor or Now Playing rule still matches, or plays out its hold. */
function heldMeta(cur: CurrentShow, rule: Rule | undefined, c: DashContext): string {
  if (rule?.trigger.type === 'now_playing') {
    return cur.until_kind === 'sensor'
      ? startedPlaying(rule.trigger, cur.start, c)
      : `${playerName(c, rule.trigger)} stopped playing. The show plays out its hold.`;
  }
  if (rule?.trigger.type === 'sports') {
    return cur.until_kind === 'sensor'
      ? `${capitalize(gameOf(rule.trigger, c))} went live at ${fmtTime(cur.start, c.tz)} and still is.`
      : `${capitalize(gameOf(rule.trigger, c))} is over.`;
  }
  if (rule?.trigger.type === 'weather') {
    return cur.until_kind === 'sensor'
      ? `The weather matched at ${fmtTime(cur.start, c.tz)} and still does.`
      : 'The weather stopped matching. The show plays out its hold.';
  }
  if (rule && isAgenda(rule.trigger)) {
    return cur.until_kind === 'sensor'
      ? `The calendar agenda matched at ${fmtTime(cur.start, c.tz)} and still does.`
      : 'The calendar agenda stopped matching. The show plays out its hold.';
  }
  return cur.until_kind === 'sensor'
    ? `${entityOf(rule, c)} turned on at ${fmtTime(cur.start, c.tz)} and is still on.`
    : `${entityOf(rule, c)} stopped matching. The show plays out its hold.`;
}

function body(s: Status, c: DashContext): Body {
  if (s.state === 'halted') {
    const at = s.error_at ? `At ${fmtTime(s.error_at, c.tz)} the` : 'The';
    const lost = s.error === RESTORE_FAILED;
    return {
      pill: { text: 'Stopped', tone: 'red' }, until: null, line: null,
      headline: text(lost ? `${c.deviceName} needs pairing again` : `${c.deviceName} rejected the pairing`),
      meta: lost
        ? `${at} director couldn’t go back to its saved receiver when setup ended, so nothing will play until it’s paired again.`
        : `${at} HomeView refused the saved pairing credentials. The director won’t try again on its own.`,
      notice: c.receiverManaged
        ? { tone: 'error', title: 'Re-pair to fix this', repair: false,
            body: `Pair the director with ${c.deviceName} again, update the stored credentials, and restart it. Play now stays off until the director restarts.` }
        : { tone: 'error', title: 'Re-pair to fix this', repair: true,
            body: `Re-pair the director with ${c.deviceName}. Play now stays off until the new pairing passes its test picture.` },
      heroSub: c.receiverManaged ? 'Stopped until the director is restarted' : 'Stopped until you re-pair', heroSource: null,
    };
  }
  if (s.state === 'unconfigured') {
    return { pill: { text: 'Not set up', tone: 'neutral' }, headline: text('Set up your HomeView'), until: null, line: null,
      meta: 'Pair the director with a HomeView to start showing your cards. Rules wait until then.',
      heroSub: 'No HomeView set up yet', heroSource: null };
  }
  if (s.state === 'setup') {
    return { pill: { text: 'Setting up', tone: 'busy' }, headline: text('Setting up the HomeView'), until: null, line: null,
      meta: 'Rules and Play now wait until the setup wizard finishes or is cancelled.',
      heroSub: 'Setting up the HomeView', heroSource: null };
  }
  const cur = s.current;
  if (cur && ACTIVE.has(s.state)) return activeBody(s, cur, c);
  if (!s.enabled) {
    return { pill: { text: 'Rules off', tone: 'neutral' }, headline: text('No rules running'), until: null, line: null,
      meta: 'Rules won’t start until they’re back on in Settings. Play now still works.', metaLinksToSettings: true,
      heroSub: 'Rules are off', heroSource: null };
  }
  if (s.state === 'backoff_today' || s.skip_until) {
    return { pill: { text: 'Off for today', tone: 'neutral' }, headline: text('Skipped for today'), until: null, line: null,
      meta: 'No rules start until midnight. Play now still works.', heroSub: 'Skipped for today', heroSource: null };
  }
  return idleBody(s, c);
}

/** "3:43 PM" today, otherwise "Mon, Dec 7 3:43 PM". */
const untilText = (iso: string, c: DashContext): string =>
  dayOffset(iso, c.now, c.tz) === 0 ? fmtTime(iso, c.tz) : `${fmtDay(iso, c.tz)} ${fmtTime(iso, c.tz)}`;

/** The halt reason when setup ended and the old receiver couldn't be put back (receiver_setup.py). */
export const RESTORE_FAILED = 'receiver_restore_failed';

/** States with a show on, on its way or coming back. */
const ACTIVE: ReadonlySet<Status['state']> = new Set(['starting', 'playing', 'retrying', 'waiting']);

/** States where nothing can play: the receiver is missing, being set up, or refused us. */
const WAITING: ReadonlySet<Status['state']> = new Set(['halted', 'unconfigured', 'setup']);

/** Shown beside a disabled Play now while there is no receiver to play on. */
const PLAY_NEEDS_SETUP = 'Set up your HomeView first';

/** One line per active pause, for the Resume banner; empty when nothing is paused. */
export function pausedLines(s: Status, c: DashContext): string[] {
  const { skip_until: skip, suppressed } = s.paused;
  return [
    ...(skip ? [`Skipped until ${untilText(skip, c)}`] : []),
    ...suppressed.map((p) => `${p.rule_name} stopped until ${untilText(p.until, c)}`),
  ];
}

export function deriveDashboard(s: Status, c: DashContext): DashboardView {
  const b = body(s, c);
  const live = s.state === 'playing';
  const manual = s.current?.rule_id === MANUAL;
  const active = ACTIVE.has(s.state);
  const busyPlaying = s.state === 'starting' || (s.state === 'playing' && !manual);
  const waiting = WAITING.has(s.state);
  const idle = !active && !waiting;
  const enabledCount = c.settings.rules.filter((r) => r.enabled).length;
  const startsToday = s.rules.some((r) => r.at !== null && dayOffset(r.at, c.now, c.tz) === 0) || armedSensor(s, c) !== undefined;
  return {
    hero: {
      sourceId: b.heroSource ?? c.settings.sources[0]?.id ?? null,
      live,
      pill: live ? { text: 'Live', tone: 'live' } : s.state === 'starting' ? { text: 'Starting', tone: 'busy' } : PILL.notShowing,
      sub: b.heroSub,
    },
    pill: b.pill,
    headline: b.headline,
    until: b.until,
    line: b.line,
    meta: b.meta,
    metaLinksToSettings: b.metaLinksToSettings ?? false,
    notice: b.notice ?? null,
    controls: {
      play: !waiting && !busyPlaying,
      playBlockedReason: s.state === 'unconfigured' || s.state === 'setup' ? PLAY_NEEDS_SETUP : null,
      playPrimary: !(s.state === 'starting' || s.state === 'playing' || s.state === 'waiting'),
      stop: active,
      stopPrimary: s.state === 'starting' || s.state === 'playing',
      skip: idle && s.enabled && !s.skip_until && s.state !== 'backoff_today' && startsToday && !dismissedToday(s, c),
    },
    upNext: deriveUpNext(s, c),
    details: {
      last: lastShow(s, c),
      ha: HA_DETAIL[s.ha],
      appleTvs: dashboardLines(c.appleTvs ?? []),
      rules: s.enabled ? `On · ${enabledCount} of ${c.settings.rules.length} enabled` : 'Off',
    },
  };
}
