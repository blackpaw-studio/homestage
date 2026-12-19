// Pure rule-form logic: per-trigger defaults, switching trigger type, and validation mirrored
// from director/rules.py (each boundary matches the server's 422 boundary).
import type {
  ActiveHours, AtvApp, Expiry, HaEventTrigger, HaStateTrigger, Match, NowPlayingTrigger, Rule, ScheduleTrigger, SportsTrigger, SunTrigger, Trigger, TriggerType,
  WeatherCondition, WeatherTrigger,
} from './api';
import { parseSportsEntity } from './activitiesForm';
import { isWholeIn, nameError, scopedErrors, type FieldErrors } from './formRules';
import { haAppsError, validPlayerId } from './haPlayerModel';

export const MAX_RULES = 20;
export const MAX_OFFSET_MIN = 240;
export const MAX_HOLD_MIN = 120;
export const MAX_CAP_MIN = 720;
export const MAX_EXPIRY_MIN = 1440;
export const DEFAULT_EXPIRY_MIN = 5;
export const DEFAULT_HOLD_MIN = 5;
export const MAX_TRIGGER_APPS = 50;
export const MIN_WITHIN_MIN = 5;
export const MAX_WITHIN_MIN = 60;
export const DEFAULT_WITHIN_MIN = 30;
const MAX_STATE_LENGTH = 255;
const MAX_ENTITY_LENGTH = 255;
export const MIN_SHOW_FOR_S = 10;
export const MAX_SHOW_FOR_S = 600;
export const DEFAULT_SHOW_FOR_S = 30;
export const MAX_EVENT_TYPES = 16;
export const MAX_EVENT_TYPE_LENGTH = 40;
export const MAX_ANY_OF = 16;
export const MAX_ANY_OF_LENGTH = 64;
export const HA_EVENT_DOMAINS: readonly string[] = ['event', 'binary_sensor'];

const HHMM = /^(?:[01]\d|2[0-3]):[0-5]\d$/;
const ENTITY_ID = /^[a-z0-9_]+\.[a-z0-9_]+$/;
const SLUG_ID = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const BUNDLE_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$/;
const INSTANT_EVENTS: ReadonlySet<string> = new Set(['sunrise', 'sunset']);

export const DEFAULT_TRIGGERS: Readonly<Record<TriggerType, Trigger>> = {
  sun: { type: 'sun', event: 'sunset', start_offset_min: -45, end_offset_min: 15 },
  schedule: { type: 'schedule', days: ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'], start: '18:00', end: '19:00' },
  ha_state: { type: 'ha_state', entity_id: '', match: { equals: 'on' }, hold_after_min: DEFAULT_HOLD_MIN, max_min: null, expires: null },
  now_playing: { type: 'now_playing', device_id: '', apps: [], hold_after_min: DEFAULT_HOLD_MIN, max_min: null },
  weather: { type: 'weather', condition: 'alert', min_severity: 'severe', hold_after_min: DEFAULT_HOLD_MIN, max_min: null },
  sports: { type: 'sports', team: '' },
  ha_event: { type: 'ha_event', entity_id: '', event_types: null, show_for_s: DEFAULT_SHOW_FOR_S },
};

/** The same trigger on another condition: the fields it doesn't use go, its own defaults come in, and hold and
 * cap carry over. The condition already set leaves the trigger as it is (so an edited severity survives). */
export function setWeatherCondition(t: WeatherTrigger, condition: WeatherCondition): WeatherTrigger {
  if (t.condition === condition) return t;
  const base = { type: 'weather', hold_after_min: t.hold_after_min, max_min: t.max_min } as const;
  if (condition === 'alert') return { ...base, condition, min_severity: 'severe' };
  if (condition === 'rain_within') return { ...base, condition, within_min: DEFAULT_WITHIN_MIN };
  return { ...base, condition };
}

const domainOf = (entityId: string): string => entityId.split('.')[0] ?? '';

/** The same pop-up on another entity. Event types only mean something on an event entity, so a binary_sensor drops them. */
export const setHaEventEntity = (t: HaEventTrigger, entityId: string): HaEventTrigger =>
  ({ ...t, entity_id: entityId, event_types: domainOf(entityId) === 'event' ? t.event_types : null });

/** Chooses or unchooses one event type. None chosen means every type; at the cap, adding returns the trigger unchanged. */
export function toggleEventType(t: HaEventTrigger, type: string): HaEventTrigger {
  const chosen = t.event_types ?? [];
  if (chosen.includes(type)) {
    const left = chosen.filter((x) => x !== type);
    return { ...t, event_types: left.length ? left : null };
  }
  return chosen.length >= MAX_EVENT_TYPES ? t : { ...t, event_types: [...chosen, type] };
}

export const emptyRule = (sourceId: string): Rule => ({
  id: null, name: '', enabled: true, source_id: sourceId, trigger: DEFAULT_TRIGGERS.sun, active_hours: null,
});

/** A new trigger of `type` with its defaults; name, source, enabled and active hours carry over. */
export const switchTrigger = (rule: Rule, type: TriggerType): Rule =>
  rule.trigger.type === type ? rule : { ...rule, trigger: DEFAULT_TRIGGERS[type] };

export const isRotate = (rule: Rule): boolean => rule.mode === 'rotate';

/** Turns rotation on or off. Off drops the key, so a take-over rule's payload and dirty check stay as before. */
export function setRotate(rule: Rule, on: boolean): Rule {
  if (on) return { ...rule, mode: 'rotate' };
  const { mode: _mode, ...rest } = rule;
  return rest;
}

export type MatchKind = 'equals' | 'any_of' | 'above' | 'below';

export const matchKind = (m: Match): MatchKind =>
  'equals' in m ? 'equals' : 'any_of' in m ? 'any_of' : 'above' in m ? 'above' : 'below';

export const setAnyOf = (values: readonly string[]): Match => ({ any_of: values });

/** The match's value as form text: the state, the first listed state, or the threshold ('' when not a number). */
function matchText(m: Match): string {
  if ('equals' in m) return m.equals;
  if ('any_of' in m) return m.any_of[0] ?? '';
  const n = 'above' in m ? m.above : m.below;
  return Number.isFinite(n) ? String(n) : '';
}

/** Changes the comparison, carrying the value across: a list starts from the old value, a single value from the first listed. */
export function switchMatch(m: Match, kind: MatchKind): Match {
  if (matchKind(m) === kind) return m;
  const text = matchText(m);
  if (kind === 'any_of') return setAnyOf(text ? [text] : []);
  return setMatch(kind, 'equals' in m && kind !== 'equals' ? '' : text);
}

/** Which chip takes focus after the one at `removed` goes, as an index into the shorter list: the next chip, else the
 * previous one; null: none is left, so the input. */
export function focusAfterRemove(count: number, removed: number): number | null {
  const left = count - 1;
  if (left <= 0) return null;
  return removed < left ? removed : left - 1;
}

/** Adds typed values (comma-separated) to a list: trimmed, blanks and repeats dropped, stopping at the cap. */
export function addAnyOfValues(values: readonly string[], typed: string): readonly string[] {
  const fresh = typed.split(',').map((v) => v.trim()).filter((v) => v !== '');
  return fresh.reduce<readonly string[]>(
    (list, v) => (list.includes(v) || list.length >= MAX_ANY_OF ? list : [...list, v]), values);
}

/** Build a match from form text; a blank or non-numeric threshold becomes NaN, which validation rejects. */
export function setMatch(kind: Exclude<MatchKind, 'any_of'>, value: string): Match {
  if (kind === 'equals') return { equals: value };
  const n = value.trim() === '' ? Number.NaN : Number(value);
  return kind === 'above' ? { above: n } : { below: n };
}

type Errors = Record<string, string>;

function timeSpanErrors(span: { start: string; end: string }, prefix: string): Errors {
  const errors: Errors = {};
  if (!HHMM.test(span.start)) errors[`${prefix}.start`] = 'Use a 24-hour time like 18:30.';
  if (!HHMM.test(span.end)) errors[`${prefix}.end`] = 'Use a 24-hour time like 18:30.';
  if (!Object.keys(errors).length && span.start === span.end) errors[prefix] = 'Start and end must differ.';
  return errors;
}

function sunErrors(t: SunTrigger): Errors {
  const errors: Errors = {};
  const offsetOk = (n: number) => isWholeIn(n, -MAX_OFFSET_MIN, MAX_OFFSET_MIN);
  const msg = `Whole minutes between −${MAX_OFFSET_MIN} and ${MAX_OFFSET_MIN}.`;
  if (!offsetOk(t.start_offset_min)) errors['trigger.start_offset_min'] = msg;
  if (!offsetOk(t.end_offset_min)) errors['trigger.end_offset_min'] = msg;
  if (!Object.keys(errors).length && INSTANT_EVENTS.has(t.event) && t.start_offset_min >= t.end_offset_min) {
    errors.trigger = 'The start offset must be before the end offset.';
  }
  return errors;
}

function scheduleErrors(t: ScheduleTrigger): Errors {
  const errors: Errors = {};
  if (t.days.length === 0) errors['trigger.days'] = 'Pick at least one day.';
  else if (new Set(t.days).size !== t.days.length) errors['trigger.days'] = 'Each day only once.';
  return { ...errors, ...timeSpanErrors(t, 'trigger') };
}

function anyOfError(values: readonly string[]): string | null {
  if (values.length < 1) return 'Add at least one state.';
  if (values.length > MAX_ANY_OF) return `Up to ${MAX_ANY_OF} states.`;
  if (values.some((v) => v.trim() === '' || v.length > MAX_ANY_OF_LENGTH)) return `Each state is 1 to ${MAX_ANY_OF_LENGTH} characters.`;
  return new Set(values.map((v) => v.trim())).size === values.length ? null : 'Each state only once.';
}

function matchError(m: Match): string | null {
  if ('any_of' in m) return anyOfError(m.any_of);
  if ('equals' in m) {
    return m.equals.length < 1 || m.equals.length > MAX_STATE_LENGTH ? 'Enter the state to match.' : null;
  }
  const n = 'above' in m ? m.above : m.below;
  return Number.isFinite(n) ? null : 'Enter a number.';
}

/** Hold and cap, shared by the triggers that keep playing after they stop matching. */
function heldErrors(t: HaStateTrigger | NowPlayingTrigger | WeatherTrigger): Errors {
  const errors: Errors = {};
  if (!isWholeIn(t.hold_after_min, 0, MAX_HOLD_MIN)) errors['trigger.hold_after_min'] = `0 to ${MAX_HOLD_MIN} minutes.`;
  if (t.max_min !== null && !isWholeIn(t.max_min, 1, MAX_CAP_MIN)) errors['trigger.max_min'] = `1 to ${MAX_CAP_MIN} minutes, or no limit.`;
  return errors;
}

function expiryErrors(expires: Expiry | null): Errors {
  const errors: Errors = {};
  if (expires === null) return errors;
  const entity = expires.entity.trim();
  if (!ENTITY_ID.test(entity) || entity.length > MAX_ENTITY_LENGTH) errors['trigger.expires.entity'] = 'Pick the entity that holds the time.';
  if (!isWholeIn(expires.after_min, 0, MAX_EXPIRY_MIN)) errors['trigger.expires.after_min'] = `0 to ${MAX_EXPIRY_MIN} minutes.`;
  return errors;
}

export function haErrors(t: HaStateTrigger): Errors {
  const errors: Errors = {};
  const entity = t.entity_id.trim();
  if (!ENTITY_ID.test(entity) || entity.length > MAX_ENTITY_LENGTH) errors['trigger.entity_id'] = 'Pick a Home Assistant entity.';
  const match = matchError(t.match);
  if (match) errors['trigger.match'] = match;
  return { ...errors, ...heldErrors(t), ...expiryErrors(t.expires ?? null) };
}

function appsError(apps: readonly string[]): string | null {
  if (apps.length > MAX_TRIGGER_APPS) return `Up to ${MAX_TRIGGER_APPS} apps.`;
  if (new Set(apps).size !== apps.length) return 'Each app only once.';
  return apps.every((id) => BUNDLE_ID.test(id)) ? null : 'An app id isn’t valid.';
}

function nowPlayingErrors(t: NowPlayingTrigger): Errors {
  const errors: Errors = {};
  if (t.entity_id !== undefined) {
    if (!validPlayerId(t.entity_id)) errors['trigger.entity_id'] = 'Pick a media player.';
  } else if (!SLUG_ID.test(t.device_id)) errors['trigger.device_id'] = 'Pick an Apple TV.';
  const apps = t.entity_id !== undefined ? haAppsError(t.apps) : appsError(t.apps);
  if (apps) errors['trigger.apps'] = apps;
  return { ...errors, ...heldErrors(t) };
}

function weatherErrors(t: WeatherTrigger): Errors {
  const errors = heldErrors(t);
  if (t.within_min !== undefined && !isWholeIn(t.within_min, MIN_WITHIN_MIN, MAX_WITHIN_MIN)) {
    errors['trigger.within_min'] = `${MIN_WITHIN_MIN} to ${MAX_WITHIN_MIN} minutes.`;
  }
  return errors;
}

function sportsErrors(t: SportsTrigger): Errors {
  return parseSportsEntity(t.team)?.teamId == null ? { 'trigger.team': 'Pick a team' } : {};
}

function eventTypesError(t: HaEventTrigger): string | null {
  const types = t.event_types;
  if (types === null) return null;
  if (domainOf(t.entity_id) !== 'event') return 'Event types only apply to an event entity.';
  if (types.length < 1 || types.length > MAX_EVENT_TYPES) return `1 to ${MAX_EVENT_TYPES} event types, or every type.`;
  return types.every((x) => x.length >= 1 && x.length <= MAX_EVENT_TYPE_LENGTH) ? null : `Each event type is 1 to ${MAX_EVENT_TYPE_LENGTH} characters.`;
}

export function haEventErrors(t: HaEventTrigger): Errors {
  const errors: Errors = {};
  const entity = t.entity_id.trim();
  if (!ENTITY_ID.test(entity) || entity.length > MAX_ENTITY_LENGTH || !HA_EVENT_DOMAINS.includes(domainOf(entity))) {
    errors['trigger.entity_id'] = 'Pick an event or binary sensor entity.';
  }
  const types = eventTypesError({ ...t, entity_id: entity });
  if (types) errors['trigger.event_types'] = types;
  if (!isWholeIn(t.show_for_s, MIN_SHOW_FOR_S, MAX_SHOW_FOR_S)) errors['trigger.show_for_s'] = `${MIN_SHOW_FOR_S} to ${MAX_SHOW_FOR_S} seconds.`;
  return errors;
}

const TRIGGER_ERRORS: { readonly [K in TriggerType]: (t: Extract<Trigger, { type: K }>) => Errors } = {
  sun: sunErrors,
  schedule: scheduleErrors,
  ha_state: haErrors,
  now_playing: nowPlayingErrors,
  weather: weatherErrors,
  sports: sportsErrors,
  ha_event: haEventErrors,
};

const triggerErrors = <T extends Trigger>(t: T): Errors =>
  (TRIGGER_ERRORS[t.type] as (t: T) => Errors)(t);

/** Keys are field paths relative to the rule, as the server reports them. Empty means valid. */
export function validateRule(rule: Rule, sourceIds: readonly string[]): FieldErrors {
  const errors: Errors = {};
  const name = nameError(rule.name);
  if (name) errors.name = name;
  if (!sourceIds.includes(rule.source_id)) errors.source_id = 'Pick a source.';
  const hours: ActiveHours | null = rule.active_hours;
  return { ...errors, ...triggerErrors(rule.trigger), ...(hours ? timeSpanErrors(hours, 'active_hours') : {}) };
}

export const validateRuleList = (rules: readonly Rule[]): FieldErrors =>
  rules.length > MAX_RULES ? { rules: `Up to ${MAX_RULES} rules.` } : {};

export const ruleErrorsFromServer = (fields: FieldErrors, index: number): FieldErrors =>
  scopedErrors(fields, 'rules', index);

const expiryPayload = (e: Expiry): Expiry => ({ ...e, entity: e.entity.trim(), attribute: e.attribute?.trim() || null });

const triggerPayload = (t: Trigger): Trigger => {
  if (t.type === 'ha_state') return { ...t, entity_id: t.entity_id.trim(), ...(t.expires ? { expires: expiryPayload(t.expires) } : {}) };
  return t.type === 'ha_event' ? { ...t, entity_id: t.entity_id.trim() } : t;
};

export const toRulePayload = (rule: Rule): Rule => ({ ...rule, name: rule.name.trim(), trigger: triggerPayload(rule.trigger) });

/** Chooses or unchooses one app; at the cap, adding returns the trigger unchanged. */
export function toggleApp(t: NowPlayingTrigger, bundleId: string): NowPlayingTrigger {
  if (t.apps.includes(bundleId)) return { ...t, apps: t.apps.filter((id) => id !== bundleId) };
  return t.apps.length >= MAX_TRIGGER_APPS ? t : { ...t, apps: [...t.apps, bundleId] };
}

export interface AppChip {
  readonly bundle_id: string;
  readonly name: string;
  /** Not in the installed list (and not seen playing): "Not on this Apple TV now". */
  readonly missing: boolean;
  /** Never seen playing, so it may not be the id the Apple TV reports (the example vs example-prime case). */
  readonly unseen: boolean;
}

/** One chip per chosen app, in order. `installed` is null while the list is unknown or unpaired. */
export function appChips(chosen: readonly string[], installed: readonly AtvApp[] | null,
  recent: readonly AtvApp[]): AppChip[] {
  const named = new Map([...(installed ?? []), ...recent].map((a) => [a.bundle_id, a.name]));
  const seen = new Set(recent.map((a) => a.bundle_id));
  const present = new Set(installed?.map((a) => a.bundle_id));
  return chosen.map((id) => ({
    bundle_id: id,
    name: named.get(id) ?? id,
    missing: installed !== null && !present.has(id) && !seen.has(id),
    unseen: !seen.has(id),
  }));
}

/** The picker's sections: apps seen playing first, then the other installed apps; each filtered by
 * name or bundle id, case-insensitively. */
export function appOptions(installed: readonly AtvApp[] | null, recent: readonly AtvApp[], query: string):
  { readonly recent: readonly AtvApp[]; readonly installed: readonly AtvApp[] } {
  const q = query.trim().toLowerCase();
  const hit = (a: AtvApp) => !q || a.name.toLowerCase().includes(q) || a.bundle_id.toLowerCase().includes(q);
  const seen = new Set(recent.map((a) => a.bundle_id));
  return { recent: recent.filter(hit), installed: (installed ?? []).filter((a) => !seen.has(a.bundle_id) && hit(a)) };
}

/** The Apps label line: chosen apps filter whether or not the app list is paired (the MRP app id
 * needs no Companion pairing), so the count shows either way. */
export function appsHint(paired: boolean, chosen: number): { readonly count: number | null; readonly text: string } {
  if (chosen > 0) return { count: chosen, text: 'chosen' };
  return { count: null, text: paired ? 'None chosen: any app counts' : 'Any app counts' };
}

/** The note under the apps row when the app list isn't paired. */
export const appsOffText = (chosen: number): string =>
  (chosen > 0 ? 'Only the chosen apps start this rule. Pair the app list to add others.' : 'Pair the app list to filter by app.');
