// The When group's footer for each trigger type. Pure text parts.
import type { Day, HaEventTrigger, HaStateTrigger, NowPlayingTrigger, ScheduleTrigger, SunDay, SportsTrigger, SunTrigger, WeatherStatus, WeatherTrigger } from './api';
import { fmtRange, fmtTime } from './format';
import { MAX_OFFSET_MIN } from './ruleForm';
import { SEVERITY_NAME, appParts, clock12, crossesMidnight, expiryWhen, matchPhrase, possessive, sportsTeamLabel, sunWindow, type AppNames, type TextPart } from './ruleText';

const b = (text: string): TextPart => ({ text, bold: true });
const t = (text: string): TextPart => ({ text });

const DAYS: readonly Day[] = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];
const DAY_NAME: Readonly<Record<Day, string>> = {
  mon: 'Monday', tue: 'Tuesday', wed: 'Wednesday', thu: 'Thursday', fri: 'Friday', sat: 'Saturday', sun: 'Sunday',
};
const OFFSET_NOTE = `Each offset can be up to ${MAX_OFFSET_MIN} min.`;

function eventText(trigger: SunTrigger, day: SunDay, tz: string): string | null {
  switch (trigger.event) {
    case 'sunrise': return day.sunrise && `sunrise ${fmtTime(day.sunrise, tz)}`;
    case 'sunset': return day.sunset && `sunset ${fmtTime(day.sunset, tz)}`;
    case 'golden_hour_morning': return day.golden_hour_morning && `golden hour ${fmtRange(day.golden_hour_morning.start, day.golden_hour_morning.end, tz)}`;
    case 'golden_hour_evening': return day.golden_hour_evening && `golden hour ${fmtRange(day.golden_hour_evening.start, day.golden_hour_evening.end, tz)}`;
  }
}

export function sunFoot(trigger: SunTrigger, today: SunDay, tz: string): TextPart[] {
  const w = sunWindow(trigger, today);
  if (!w) return [t(`No window today with these offsets. ${OFFSET_NOTE}`)];
  const event = eventText(trigger, today, tz);
  return [t('Today '), b(fmtRange(w.start, w.end, tz)), t(`${event ? ` · ${event}` : ''}. ${OFFSET_NOTE}`)];
}

export function scheduleFoot(trigger: ScheduleTrigger): TextPart[] {
  if (!crossesMidnight(trigger.start, trigger.end)) {
    return [t('Plays '), b(`${clock12(trigger.start)} – ${clock12(trigger.end)}`), t(' on each day you pick.')];
  }
  const last = [...DAYS].reverse().find((d) => trigger.days.includes(d)) ?? 'sat';
  const next = DAYS[(DAYS.indexOf(last) + 1) % DAYS.length] ?? 'sun';
  return [
    t('Ends at '), b(`${clock12(trigger.end)} the next morning`),
    t(`. A window that starts ${DAY_NAME[last]} night ends early ${DAY_NAME[next]}.`),
  ];
}

/** How the sensor starts matching, and how it stops (present tense and infinitive). */
function sensorVerbs(trigger: HaStateTrigger, unit: string): { start: string; stops: string; stop: string; numeric: boolean } {
  const m = trigger.match;
  if ('above' in m) return { start: 'goes ', stops: 'drops back', stop: 'drop back', numeric: true };
  if ('below' in m) return { start: 'drops ', stops: 'rises back', stop: 'rise back', numeric: true };
  if ('any_of' in m) return { start: 'turns one of ', stops: 'stops being any of them', stop: 'stop being any of them', numeric: false };
  const v = m.equals;
  if (v === 'on') return { start: 'turns ', stops: 'turns off', stop: 'turn off', numeric: false };
  if (v === 'off') return { start: 'turns ', stops: 'turns on', stop: 'turn on', numeric: false };
  return { start: 'turns ', stops: `stops being ${matchPhrase(m, unit)}`, stop: `stop being ${matchPhrase(m, unit)}`, numeric: false };
}

export function sensorFoot(trigger: HaStateTrigger, unit: string): TextPart[] {
  const v = sensorVerbs(trigger, unit);
  const start = [t(`Starts when it ${v.start}`), b(matchPhrase(trigger.match, unit)), t('.')];
  const nan = v.numeric ? [t(' A state that isn’t a number never matches.')] : [];
  const hold = trigger.hold_after_min === 0 ? `as soon as it ${v.stops}` : `${trigger.hold_after_min} min after it ${v.stops}`;
  const cap = trigger.max_min;
  const end = cap === null
    ? ` Ends ${hold}.`
    : ` Ends ${hold}, or ${cap} min after it started, whichever is first. After a ${cap}-min cutoff it waits for the sensor to ${v.stop} before it can start again.`;
  const expires = trigger.expires
    ? ` It also ends ${expiryWhen(trigger.expires)}; after that it waits for the sensor to ${v.stop} before it can start again.` : '';
  return [...start, ...nan, t(end + expires)];
}

const NUMERIC_STATE = /^-?\d+(?:\.\d+)?\s*(\S.*)?$/;

/** The unit on a numeric state ("41 dB" → "dB"); empty for a word or a bare number. */
export const unitOf = (state: string): string => NUMERIC_STATE.exec(state.trim())?.[1]?.trim() ?? '';

/** "Starts when Living Room Apple TV plays in **Apple TV+** or **Plex**. Other apps don’t start it. Ends …" */
export function nowPlayingFoot(trigger: NowPlayingTrigger, device: string, apps: AppNames): TextPart[] {
  const filtered = trigger.apps.length > 0;
  const start = filtered
    ? [t(`Starts when ${device}`), ...appParts(trigger.apps, apps), t('. Other apps don’t start it.')]
    : [t(`Starts whenever ${device} plays anything.`)];
  const stops = filtered ? 'pauses, stops or switches to an app not on the list' : 'pauses or stops';
  const hold = trigger.hold_after_min === 0 ? `as soon as it ${stops}` : `${trigger.hold_after_min} min after it ${stops}`;
  const cap = trigger.max_min;
  const end = cap === null
    ? ` Ends ${hold}.`
    : ` Ends ${hold}, or ${cap} min after it started, whichever is first. After a ${cap}-min cutoff it waits for ${device} to stop playing before it can start again.`;
  return [...start, t(end)];
}

/** "Starts when **NBA team 18**'s game goes live. Ends as soon as it is over." */
export function sportsFoot(trigger: SportsTrigger, teamName?: string): TextPart[] {
  return [t('Starts when '), b(`${possessive(sportsTeamLabel(trigger, teamName))} game`), t(' goes live. Ends as soon as it is over, so the final score doesn’t keep it playing.')];
}

/** "Shows Navy Yard for 30 s each time Smart detection reports person, then goes back to what was playing." */
export function haEventFoot(trigger: HaEventTrigger, name: string): TextPart[] {
  const types = trigger.event_types?.join(', ');
  const when = trigger.entity_id.startsWith('binary_sensor.') ? [b(name), t(' turns on')]
    : types ? [b(name), t(' reports '), b(types)] : [b(name), t(' fires (any type)')];
  return [t('Pops up for '), b(`${trigger.show_for_s} s`), t(' each time '), ...when,
    t('. Another one inside that time starts it over. It outranks Play now and every other rule.')];
}

/** "Starts when an NWS alert of **Severe** or worse is active. Ends 5 min after the alert clears." */
export function weatherFoot(trigger: WeatherTrigger): TextPart[] {
  const alert = trigger.condition === 'alert';
  const start = trigger.condition === 'alert'
    ? [t('Starts when an NWS alert of '), b(SEVERITY_NAME[trigger.min_severity]),
      t(trigger.min_severity === 'extreme' ? ' alert is active.' : ' or worse is active.')]
    : trigger.condition === 'raining' ? [t('Starts when it is raining.')]
      : [t('Starts when rain is expected within '), b(`${trigger.within_min} min`), t(', or it is already raining.')];
  const clears = alert ? 'the alert clears' : 'the rain stops';
  const hold = trigger.hold_after_min === 0 ? `as soon as ${clears}` : `${trigger.hold_after_min} min after ${clears}`;
  const cap = trigger.max_min;
  const end = cap === null
    ? ` Ends ${hold}.`
    : ` Ends ${hold}, or ${cap} min after it started, whichever is first. After a ${cap}-min cutoff it waits for ${alert ? 'the alert to clear' : 'the rain to stop'} before it can start again.`;
  return [...start, t(end)];
}

/** What the trigger's built-in source is missing right now, or null when it can answer. Informational only. */
export function weatherSourceNote(trigger: WeatherTrigger, status: WeatherStatus): string | null {
  if (trigger.condition === 'alert') {
    if (status.alerts === 'not_covered') return 'The NWS doesn’t cover this location, so this rule won’t match.';
    return status.alerts === 'waiting' ? 'No alert data yet.' : null;
  }
  return status.rain === 'waiting' ? 'No rain data yet.' : null;
}
