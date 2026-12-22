// Plain-language text for rules: summaries, hours, readback, and draft sun windows.
// Pure; every sentence the UI shows about a rule is generated here, never typed.
import type {
  ActiveHours, Day, Expiry, HaEventTrigger, Match, NowPlayingTrigger, Rule, SunDay, SportsTrigger, SunEvent, SunTrigger, Trigger, WeatherSeverity, WeatherTrigger, WindowSpan,
} from './api';
import { SPORTS_LEAGUES, parseSportsEntity } from './activitiesForm';
import { playerKeyOf } from './haPlayerModel';
import { minutesOfDay } from './format';
import { isAgenda } from './needsHa';

const MINUTE_MS = 60_000;
const DAY_ORDER: readonly Day[] = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];
const DAY_SHORT: Readonly<Record<Day, string>> = {
  mon: 'Mon', tue: 'Tue', wed: 'Wed', thu: 'Thu', fri: 'Fri', sat: 'Sat', sun: 'Sun',
};
const EVENT_NAME: Readonly<Record<SunEvent, string>> = {
  sunrise: 'sunrise',
  sunset: 'sunset',
  golden_hour_morning: 'Morning golden hour',
  golden_hour_evening: 'Evening golden hour',
};
export const isInstant = (event: SunEvent): boolean => event === 'sunrise' || event === 'sunset';

const minutesOf = (hhmm: string): number => {
  const [h = 0, m = 0] = hhmm.split(':').map(Number);
  return h * 60 + m;
};

/** "19:00" → "7:00 PM". */
export function clock12(hhmm: string): string {
  const total = minutesOf(hhmm);
  const h = Math.floor(total / 60);
  const m = String(total % 60).padStart(2, '0');
  return `${h % 12 === 0 ? 12 : h % 12}:${m} ${h < 12 ? 'AM' : 'PM'}`;
}

export const crossesMidnight = (start: string, end: string): boolean => minutesOf(end) <= minutesOf(start);

export const hoursText = (h: ActiveHours): string => `${clock12(h.start)} – ${clock12(h.end)}`;

export function daysText(days: readonly Day[]): string {
  const set = new Set(days);
  const has = (list: readonly Day[]) => list.every((d) => set.has(d)) && set.size === list.length;
  if (set.size === 7) return 'Every day';
  if (has(['mon', 'tue', 'wed', 'thu', 'fri'])) return 'Weekdays';
  if (has(['sat', 'sun'])) return 'Weekends';
  return DAY_ORDER.filter((d) => set.has(d)).map((d) => DAY_SHORT[d]).join(', ');
}

/** Whether `iso` falls inside the active hours, read in the location's zone. */
export function inHours(hours: ActiveHours | null, iso: string, tz: string): boolean {
  if (!hours) return true;
  const t = minutesOfDay(iso, tz);
  const a = minutesOf(hours.start);
  const b = minutesOf(hours.end);
  return a < b ? t >= a && t < b : t >= a || t < b;
}

/** An offset in words against an edge: "45 min before", "15 min after", "" for zero. */
const offsetWords = (minutes: number, before = 'before', after = 'after'): string =>
  minutes === 0 ? '' : `${Math.abs(minutes)} min ${minutes < 0 ? before : after}`;

function sunSummary(t: SunTrigger): string {
  const event = EVENT_NAME[t.event];
  if (isInstant(t.event)) {
    const start = offsetWords(t.start_offset_min);
    const end = offsetWords(t.end_offset_min);
    if (!start) return `${event} to ${end || event} ${end ? event : ''}`.trim();
    return `${start} to ${end ? `${end} ${event}` : event}`;
  }
  const start = offsetWords(t.start_offset_min);
  const end = offsetWords(t.end_offset_min);
  if (!start && !end) return event;
  return `${event}, ${start ? `${start} it starts` : 'from its start'} to ${end ? `${end} it ends` : 'its end'}`;
}

export function matchPhrase(m: Match, unit = ''): string {
  const tail = unit ? ` ${unit}` : '';
  if ('equals' in m) return m.equals;
  if ('any_of' in m) return orList(m.any_of);
  return 'above' in m ? `above ${m.above}${tail}` : `below ${m.below}${tail}`;
}

/** App names by bundle id; an unknown id reads as itself. */
export type AppNames = Readonly<Record<string, string>>;

/** "a", "a or b", "a, b or c". */
export const orList = (items: readonly string[]): string =>
  items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} or ${items[items.length - 1]}`;

/** "Apple TV+, Disney+ or Plex": a trigger's apps by name. */
export function appsText(ids: readonly string[], apps: AppNames): string {
  return orList(ids.map((id) => apps[id] ?? id));
}

/** "While Living Room plays · Plex", "· 3 apps", or nothing more for any app. */
function nowPlayingSummary(t: NowPlayingTrigger, device: string, apps: AppNames): string {
  const n = t.apps.length;
  const which = n === 0 ? '' : n === 1 ? ` · ${appsText(t.apps, apps)}` : ` · ${n} apps`;
  return `While ${device} plays${which}`;
}

export const SEVERITY_NAME: Readonly<Record<WeatherSeverity, string>> = { moderate: 'Moderate', severe: 'Severe', extreme: 'Extreme' };

function weatherSummary(t: WeatherTrigger): string {
  if (t.condition === 'alert') return `Weather alert ≥ ${SEVERITY_NAME[t.min_severity]}`;
  return t.condition === 'raining' ? 'Raining now' : `Rain within ${t.within_min} min`;
}

/** "NBA team 18": the trigger only holds the id, so a caller that knows the team's name passes it instead. */
export function sportsTeamLabel(t: SportsTrigger, teamName?: string): string {
  const parsed = parseSportsEntity(t.team);
  if (teamName) return teamName;
  if (parsed === null || parsed.teamId === null) return 'a team';
  return `${SPORTS_LEAGUES.find((l) => l.id === parsed.league)?.label ?? parsed.league} team ${parsed.teamId}`;
}

export const possessive = (name: string): string => (name.endsWith('s') ? `${name}’` : `${name}’s`);

/** "person, vehicle" for a filtered trigger; null when every type counts. */
const eventTypesText = (t: HaEventTrigger): string | null => (t.event_types === null ? null : t.event_types.join(', '));

/** "Navy Yard Smart detection: person, 30 s", or "Doorbell, 30 s" with no type filter. */
function haEventSummary(t: HaEventTrigger, name: string): string {
  const types = eventTypesText(t);
  return types === null ? `${name}, ${t.show_for_s} s` : `${name}: ${types}, ${t.show_for_s} s`;
}

/** One line per trigger: "45 min before to 15 min after sunset", "Fri, Sat · 10:00 PM – 1:00 AM".
 * `subjectName` is the sensor's or the Apple TV's name, when known. */
export function triggerSummary(t: Trigger, subjectName?: string, apps: AppNames = {}): string {
  switch (t.type) {
    case 'sun': return sunSummary(t);
    case 'schedule': return `${daysText(t.days)} · ${clock12(t.start)} – ${clock12(t.end)}`;
    case 'ha_state': return `While ${isAgenda(t) ? 'Calendar agenda' : subjectName ?? t.entity_id} is ${matchPhrase(t.match)}`;
    case 'now_playing': return nowPlayingSummary(t, subjectName ?? playerKeyOf(t), apps);
    case 'weather': return weatherSummary(t);
    case 'sports': return `While ${possessive(sportsTeamLabel(t, subjectName))} game is live`;
    case 'ha_event': return haEventSummary(t, subjectName ?? t.entity_id);
  }
}

const shift = (iso: string, minutes: number): string =>
  new Date(new Date(iso).getTime() + minutes * MINUTE_MS).toISOString();

/** The window a sun trigger gives on a day, mirroring the server's evaluator; null when empty. */
export function sunWindow(t: SunTrigger, day: SunDay): WindowSpan | null {
  const base = t.event === 'sunrise' ? day.sunrise && { start: day.sunrise, end: day.sunrise }
    : t.event === 'sunset' ? day.sunset && { start: day.sunset, end: day.sunset }
      : t.event === 'golden_hour_morning' ? day.golden_hour_morning : day.golden_hour_evening;
  if (!base) return null;
  const start = shift(base.start, t.start_offset_min);
  const end = shift(base.end, t.end_offset_min);
  return new Date(start) < new Date(end) ? { start, end } : null;
}

export interface TextPart { readonly text: string; readonly bold?: boolean }

const b = (text: string): TextPart => ({ text, bold: true });
const t = (text: string): TextPart => ({ text });

function sunReadback(trigger: SunTrigger): TextPart[] {
  const event = EVENT_NAME[trigger.event].toLowerCase();
  if (isInstant(trigger.event)) {
    const start = offsetWords(trigger.start_offset_min);
    const end = offsetWords(trigger.end_offset_min);
    return [t(' from '), b(start ? `${start} ${event}` : event), t(' to '), b(end || event), t('.')];
  }
  return [t(' during the '), b(event), ...(trigger.start_offset_min || trigger.end_offset_min
    ? [t(`, ${sunSummary(trigger).split(', ').slice(1).join(', ')}`)] : []), t('.')];
}

const capText = (maxMin: number | null): string =>
  (maxMin === null ? '' : `, and never longer than ${maxMin} min at a time`);

/** "5 min after the eta time in sensor.order_eta", or "when the time in sensor.order_eta passes" at 0 min. */
export const expiryWhen = (e: Expiry): string => {
  const time = e.attribute ? `the ${e.attribute} time in ${e.entity}` : `the time in ${e.entity}`;
  return e.after_min === 0 ? `when ${time} passes` : `${e.after_min} min after ${time}`;
};

const expiryText = (e: Expiry | null | undefined): string => (e ? `, and ends ${expiryWhen(e)}` : '');

/** " plays in Apple TV+, Disney+ or Plex" with each app bold, or " plays anything". */
export function appParts(ids: readonly string[], apps: AppNames): TextPart[] {
  if (ids.length === 0) return [t(' plays anything')];
  return ids.flatMap((id, i) => [
    t(i === 0 ? ' plays in ' : i === ids.length - 1 ? ' or ' : ', '), b(apps[id] ?? id),
  ]);
}

function weatherReadback(trigger: WeatherTrigger): TextPart[] {
  if (trigger.condition === 'alert') {
    const worse = trigger.min_severity === 'extreme' ? '' : ' or worse';
    return [t(' while a weather alert is '), b(`${SEVERITY_NAME[trigger.min_severity]}${worse}`)];
  }
  return trigger.condition === 'raining' ? [t(' while '), b('it is raining')]
    : [t(' when '), b(`rain is expected within ${trigger.within_min} min`), t(', or it is raining')];
}

function haEventWhen(trigger: HaEventTrigger): TextPart[] {
  if (trigger.entity_id.startsWith('binary_sensor.')) return [t(' turns on')];
  const types = eventTypesText(trigger);
  return types === null ? [t(' fires')] : [t(' reports '), b(types)];
}

/** "Plays Camera from 45 min before sunset to 15 min after." as bold/plain parts. `subjectName`
 * is the sensor's or the Apple TV's name; `apps` names a Now Playing trigger's apps. */
export function readback(rule: Rule, sourceName: string, subjectName?: string, unit = '',
  apps: AppNames = {}): TextPart[] {
  const head = [t('Plays '), b(sourceName)];
  const hours = rule.active_hours
    ? [t(`, between ${clock12(rule.active_hours.start)} and ${clock12(rule.active_hours.end)}`)]
    : [];
  const trig = rule.trigger;
  switch (trig.type) {
    case 'sun':
      return [...head, ...sunReadback(trig).slice(0, -1), ...hours, t('.')];
    case 'schedule': {
      if (trig.days.length === 0) return [...head, t(' on '), b('no days yet'), t('.')];
      const end = crossesMidnight(trig.start, trig.end) ? `${clock12(trig.end)} the next morning` : clock12(trig.end);
      return [...head, t(' on '), b(daysText(trig.days)), t(', '), b(`${clock12(trig.start)} to ${end}`), ...hours, t('.')];
    }
    case 'ha_state':
      return [
        ...head, t(' while '), b(subjectName ?? trig.entity_id), t(' is '), b(matchPhrase(trig.match, unit)), ...hours,
        t(`. It keeps playing for ${trig.hold_after_min} min after it stops matching${capText(trig.max_min)}${expiryText(trig.expires)}.`),
      ];
    case 'now_playing':
      return [
        ...head, t(' while '), b(subjectName ?? playerKeyOf(trig)), ...appParts(trig.apps, apps), ...hours,
        t(trig.apps.length ? '. Other apps don’t start it.' : '.'),
        t(` It keeps playing for ${trig.hold_after_min} min after it pauses, stops or switches app${capText(trig.max_min)}.`),
      ];
    case 'weather': {
      const clears = trig.condition === 'alert' ? 'the alert clears' : 'the rain stops';
      return [
        ...head, ...weatherReadback(trig), ...hours,
        t(`. It keeps playing for ${trig.hold_after_min} min after ${clears}${capText(trig.max_min)}.`),
      ];
    }
    case 'ha_event':
      return [...head, t(` for ${trig.show_for_s} s when `), b(subjectName ?? (trig.entity_id || 'the entity')), ...haEventWhen(trig), ...hours,
        t(', then goes back to what was playing.')];
    case 'sports':
      return [...head, t(' while '), b(`${possessive(sportsTeamLabel(trig, subjectName))} game`), t(' is live'), ...hours,
        t('. It stops when the game ends.')];
  }
}
