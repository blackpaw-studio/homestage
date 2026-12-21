// The Activities page's draft: pure edits on the ordered list, validation that mirrors director/activities/model.py
// and director/settings.py, and the payload the server takes. List order is priority.
import type { Activity, ActivitySymbol, AlertSeverity, ActivityTemplate, ActivityTemplateType, HaStateTrigger, PlayerKey } from './api';
import { nameError, scopedErrors, type FieldErrors } from './formRules';
import { DEFAULT_HOLD_MIN, haErrors } from './ruleForm';
import { moveTo } from './ruleOrder';

export const MAX_ACTIVITIES = 10;
/** The compact beside the island rotates through the later active activities: whole seconds (settings.py). */
export const DEFAULT_COMPACT_ROTATE_S = 10;
export const MIN_COMPACT_ROTATE_S = 5;
export const MAX_COMPACT_ROTATE_S = 60;
export const MAX_TITLE_LENGTH = 60;
export const DEFAULT_RAIN_ATTRIBUTE = 'forecast';
export const TEXT_SYMBOLS: readonly ActivitySymbol[] = ['bell', 'garage', 'cloud_rain'];
/** The virtual entity the NWS poller serves: an alert activity always reads it, so it has no entity picker. */
export const NWS_ALERTS = 'nws.alerts';
/** The virtual entity the built-in rain poller serves (Open-Meteo or Pirate Weather): no Home Assistant entity needed. */
export const WEATHER_RAIN = 'weather.rain';
/** The virtual entity the agenda poller serves (today's events from the saved calendars): a calendar activity always reads it. */
export const AGENDA_TODAY = 'agenda.today';
/** The next-up chip's lead: whole minutes before the event it appears (director/activities/model.py). */
export const MIN_LEAD_MIN = 5;
export const MAX_LEAD_MIN = 180;
export const DEFAULT_LEAD_MIN = 30;
/** The most calendars the settings take (director/settings.py MAX_CALENDARS). */
export const MAX_CALENDARS = 10;
/** The leagues the built-in scores cover, in the order the League dropdown lists them (director/sports/ids.py). */
export const SPORTS_LEAGUES = [
  { id: 'nba', label: 'NBA' }, { id: 'nfl', label: 'NFL' }, { id: 'mlb', label: 'MLB' }, { id: 'nhl', label: 'NHL' }, { id: 'wnba', label: 'WNBA' },
] as const;
export type SportsLeague = (typeof SPORTS_LEAGUES)[number]['id'];
export const ALERT_SEVERITIES: readonly AlertSeverity[] = ['Extreme', 'Severe', 'Moderate', 'Minor', 'Unknown'];
export const TEMPLATE_LABELS: Readonly<Record<ActivityTemplateType, string>> = {
  rain: 'Rain in the next hour',
  text: 'Text',
  score: 'Live score',
  alert: 'Weather alerts',
  now_playing: 'Now playing',
  calendar: 'Next up',
};

const SPORTS_PREFIX = 'sports.';
const NOW_PLAYING_ENTITY = /^now_playing\.(?:atv|ha)_[a-z0-9_]+$/;
const SPORTS_ENTITY = new RegExp('^sports\\.(' + SPORTS_LEAGUES.map((l) => l.id).join('|') + ')_([1-9][0-9]{0,5})?$');
const ENTITY_ID = /^[a-z0-9_]+\.[a-z0-9_]+$/;
const ATTRIBUTE = /^[a-z0-9_]{1,64}$/;
const SUBTITLE = /^(?:state|since_change|attribute:[a-z0-9_]{1,64})$/;
const ATTRIBUTE_PREFIX = 'attribute:';

export const DEFAULT_TEMPLATES: Readonly<Record<ActivityTemplateType, ActivityTemplate>> = {
  rain: { type: 'rain', attribute: DEFAULT_RAIN_ATTRIBUTE },
  text: { type: 'text', title: '', subtitle: 'state', symbol: 'bell' },
  score: { type: 'score', note_attribute: null },
  alert: { type: 'alert', min_severity: 'Moderate' },
  now_playing: { type: 'now_playing' },
  calendar: { type: 'calendar', lead_min: DEFAULT_LEAD_MIN },
};

/** A condition to start from when "Active when" moves from the template's default to a custom one. */
export const emptyCondition = (entity: string): HaStateTrigger => ({
  // A built-in team is no Home Assistant entity, so a custom condition on it starts empty.
  type: 'ha_state', entity_id: entity.startsWith(SPORTS_PREFIX) ? '' : entity,
  match: { equals: 'on' }, hold_after_min: DEFAULT_HOLD_MIN, max_min: null,
});

export const emptyActivity = (): Activity => ({
  id: null, name: '', enabled: true, entity: '', template: DEFAULT_TEMPLATES.text, active_when: null,
});

export const isBuiltInRain = (activity: Activity): boolean => activity.template.type === 'rain' && activity.entity === WEATHER_RAIN;

/** Rain reads the built-in weather source or a Home Assistant entity. Built-in fixes the entity and the attribute;
 * going back to Home Assistant drops the fixed id so one is picked. */
export const setRainSource = (activity: Activity, source: 'builtin' | 'ha'): Activity => {
  if (activity.template.type !== 'rain' || isBuiltInRain(activity) === (source === 'builtin')) return activity;
  return source === 'builtin'
    ? { ...activity, entity: WEATHER_RAIN, template: { type: 'rain', attribute: DEFAULT_RAIN_ATTRIBUTE } }
    : { ...activity, entity: '' };
};

/** A built-in team's entity id as league and ESPN team id; the team is null while only a league is chosen
 * (`sports.nba_`). Null for anything that is not a built-in team id. */
export const parseSportsEntity = (entity: string): { readonly league: SportsLeague; readonly teamId: string | null } | null => {
  const m = SPORTS_ENTITY.exec(entity);
  return m === null ? null : { league: m[1] as SportsLeague, teamId: m[2] ?? null };
};

export const sportsEntity = (league: SportsLeague, teamId: string | null): string => SPORTS_PREFIX + league + '_' + (teamId ?? '');

/** The built-in player an activity reads (director/now_playing_ids.py): an Apple TV by its id, an HA player by its
 * object id, each with underscores, since an entity id has no hyphen. */
export const npEntity = (player: PlayerKey): string =>
  player.device_id !== undefined
    ? `now_playing.atv_${player.device_id.replace(/-/g, '_')}`
    : `now_playing.ha_${(player.entity_id ?? '').replace(/^media_player\./, '')}`;

/** A now playing activity: it reads a built-in player, never a Home Assistant entity. */
export const isBuiltInNowPlaying = (activity: Activity): boolean => activity.template.type === 'now_playing';

/** A score activity on a built-in team (or one being set up: a league with no team yet). */
export const isBuiltInScore = (activity: Activity): boolean => activity.template.type === 'score' && activity.entity.startsWith(SPORTS_PREFIX);

/** A score reads the built-in ESPN source or a Home Assistant entity. Built-in starts at the NBA with no team picked;
 * going back to Home Assistant drops the id so an entity is picked. */
export const setScoreSource = (activity: Activity, source: 'builtin' | 'ha'): Activity => {
  if (activity.template.type !== 'score' || isBuiltInScore(activity) === (source === 'builtin')) return activity;
  return { ...activity, entity: source === 'builtin' ? sportsEntity('nba', null) : '' };
};

/** The same activity on another template, with that template's defaults. */
export const setTemplateType = (activity: Activity, type: ActivityTemplateType): Activity => {
  if (activity.template.type === type) return activity;
  // The alert type, now playing, built-in rain and built-in scores own their entity; leaving them must not carry
  // `nws.alerts`, `now_playing.*`, `weather.rain` or a `sports.*` id into a template that would read it as HA's, and
  // arriving at now playing must not carry an HA entity into one that reads a player.
  const owned = activity.template.type === 'alert' || activity.template.type === 'calendar' || isBuiltInNowPlaying(activity) || isBuiltInRain(activity) || isBuiltInScore(activity);
  const entity = type === 'alert' ? NWS_ALERTS : type === 'calendar' ? AGENDA_TODAY : type === 'now_playing' || owned ? '' : activity.entity;
  return { ...activity, entity, template: DEFAULT_TEMPLATES[type] };
};

export const addActivity = <T>(list: readonly T[], item: T): readonly T[] => [...list, item];
export const removeActivity = <T>(list: readonly T[], index: number): readonly T[] => list.filter((_, i) => i !== index);
export const moveActivity = <T>(list: readonly T[], from: number, to: number): readonly T[] => moveTo(list, from, to);

/** An activity in the draft, with a key that stays with it through reorders (a saved one's id, else minted). */
export interface Row {
  readonly key: string;
  readonly activity: Activity;
}

let minted = 0;
export const newRow = (activity: Activity): Row => ({ key: activity.id ?? `new-${++minted}`, activity });
export const rowsOf = (list: readonly Activity[]): readonly Row[] => list.map(newRow);

/** `attribute:<name>` → the name; the other subtitles have none. */
export const subtitleAttribute = (subtitle: string): string | null =>
  subtitle.startsWith(ATTRIBUTE_PREFIX) ? subtitle.slice(ATTRIBUTE_PREFIX.length) : null;

type Errors = Record<string, string>;

function templateErrors(t: ActivityTemplate): Errors {
  const attribute = 'Use lowercase letters, digits and underscores.';
  if (t.type === 'rain') return ATTRIBUTE.test(t.attribute) ? {} : { 'template.attribute': attribute };
  if (t.type === 'alert' || t.type === 'now_playing') return {};
  if (t.type === 'calendar') {
    return Number.isInteger(t.lead_min) && t.lead_min >= MIN_LEAD_MIN && t.lead_min <= MAX_LEAD_MIN
      ? {} : { 'template.lead_min': `Use ${MIN_LEAD_MIN} to ${MAX_LEAD_MIN} minutes.` };
  }
  if (t.type === 'score') {
    return t.note_attribute === null || t.note_attribute.trim() === '' || ATTRIBUTE.test(t.note_attribute)
      ? {} : { 'template.note_attribute': attribute };
  }
  const errors: Errors = {};
  const title = t.title.trim();
  if (!title) errors['template.title'] = 'Give it a title.';
  else if (title.length > MAX_TITLE_LENGTH) errors['template.title'] = `Keep the title to ${MAX_TITLE_LENGTH} characters.`;
  if (!SUBTITLE.test(t.subtitle)) errors['template.subtitle'] = 'Name an attribute: lowercase letters, digits and underscores.';
  return errors;
}

/** Only the entity and the match are evaluated for an activity, so hold and cap are not checked. */
function conditionErrors(c: HaStateTrigger): Errors {
  const found = haErrors(c);
  const out: Errors = {};
  for (const key of ['entity_id', 'match'] as const) {
    const message = found[`trigger.${key}`];
    if (message) out[`active_when.${key}`] = message;
  }
  return out;
}

/** Keys are paths relative to the activity, as the server reports them. Empty means valid. */
export function validateActivity(activity: Activity): FieldErrors {
  const errors: Errors = {};
  const name = nameError(activity.name);
  if (name) errors.name = name;
  if (activity.template.type === 'alert') {
    if (activity.entity !== NWS_ALERTS) errors.entity = 'Weather alerts read the National Weather Service.';
  } else if (activity.template.type === 'calendar') {
    if (activity.entity !== AGENDA_TODAY) errors.entity = 'The next-up chip reads your calendars.';
  } else if (activity.template.type === 'now_playing') {
    if (!NOW_PLAYING_ENTITY.test(activity.entity.trim())) errors.entity = 'Pick a player.';
  } else if (isBuiltInScore(activity)) {
    if (parseSportsEntity(activity.entity.trim())?.teamId == null) errors.entity = 'Pick a team.';
  } else if (!ENTITY_ID.test(activity.entity.trim())) errors.entity = 'Pick a Home Assistant entity.';
  return { ...errors, ...templateErrors(activity.template), ...(activity.active_when ? conditionErrors(activity.active_when) : {}) };
}

/** List-level errors, keyed by the server's path: too many, or one id used twice. */
export function validateActivities(list: readonly Activity[]): FieldErrors {
  const errors: Errors = {};
  if (list.length > MAX_ACTIVITIES) errors.activities = `Up to ${MAX_ACTIVITIES} activities.`;
  const seen = new Set<string>();
  list.forEach((a, i) => {
    if (a.id === null) return;
    if (seen.has(a.id)) errors[`activities.${i}.id`] = 'Each activity needs its own id.';
    seen.add(a.id);
  });
  return errors;
}

/** Errors for every activity, keyed `activities.<i>.<field>`: what blocks a save. */
export function validateAll(list: readonly Activity[]): FieldErrors {
  const each = list.flatMap((a, i) => Object.entries(validateActivity(a)).map(([k, v]) => [`activities.${i}.${k}`, v] as const));
  return { ...validateActivities(list), ...Object.fromEntries(each) };
}

export const activityErrorsFromServer = (fields: FieldErrors, index: number): FieldErrors =>
  scopedErrors(fields, 'activities', index);

const payloadTemplate = (t: ActivityTemplate): ActivityTemplate => {
  if (t.type === 'text') return { ...t, title: t.title.trim() };
  if (t.type === 'score') return { ...t, note_attribute: t.note_attribute?.trim() ? t.note_attribute.trim() : null };
  return t;
};

/** What is sent: trimmed text, and a condition without hold or cap (the server evaluates only entity and match). */
export const toActivityPayload = (activity: Activity): Activity => ({
  ...activity,
  name: activity.name.trim(),
  entity: activity.entity.trim(),
  template: payloadTemplate(activity.template),
  active_when: activity.active_when === null ? null
    : { ...activity.active_when, entity_id: activity.active_when.entity_id.trim(), hold_after_min: DEFAULT_HOLD_MIN, max_min: null },
});


/** The stored compact rotation: the server omits its default. */
export const compactRotateOf = (settings: { readonly compact_rotate_s?: number }): number =>
  settings.compact_rotate_s ?? DEFAULT_COMPACT_ROTATE_S;

/** An error for a typed compact rotation, or null. */
export const validateCompactRotate = (seconds: number): string | null =>
  Number.isInteger(seconds) && seconds >= MIN_COMPACT_ROTATE_S && seconds <= MAX_COMPACT_ROTATE_S
    ? null : `Between ${MIN_COMPACT_ROTATE_S} and ${MAX_COMPACT_ROTATE_S} seconds.`;
