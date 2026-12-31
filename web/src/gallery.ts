// The setup gallery's recipes: pure functions from the loaded settings and a few inputs to the settings to save.
// There is no server-side recipe store; the result goes through the normal whole-settings PUT and its validation.
// New items carry `id: null` and are appended. Only turning off the agenda rule changes something already saved.
import { defaultLabel } from './briefingForm';
import { calendarCount } from './calendarSourcesForm';
import type { Activity, Card, Expiry, PlayerKey, Rule, RulesSettings, Source, StreamSource, SunTrigger, TemperatureUnit } from './api';
import { AGENDA_TODAY, DEFAULT_LEAD_MIN, DEFAULT_TEMPLATES, MAX_ACTIVITIES, MAX_LEAD_MIN, MIN_LEAD_MIN, NWS_ALERTS, WEATHER_RAIN, npEntity, sportsEntity, type SportsLeague } from './activitiesForm';
import { MAX_NAME_LENGTH } from './formRules';
import { DEFAULT_HOLD_MIN, DEFAULT_SHOW_FOR_S, DEFAULT_TRIGGERS, MAX_RULES } from './ruleForm';
import { MAX_SOURCES } from './sourceForm';
import { DELIVERY_ROLES, DELIVERY_STATES, PROGRESS_ROLES, PROGRESS_STATES, cardName, deliveryCard, deliveryExpiry, progressCard, withinOptions } from './galleryCards';

/** Which pickers a recipe's card shows. `calendar` has none: it only needs a calendar in the settings. `lead` is a number of minutes, `unit` °F or °C. */
export type InputKind = 'team' | 'player' | 'source' | 'window' | 'entity' | 'calendar' | 'lead' | 'unit';
export type RecipeGroup = 'Cards' | 'Rules';

export interface TeamPick { readonly league: SportsLeague; readonly id: string; readonly name: string }

/** A picked Home Assistant entity: its id, the name the picker showed and, when it says, the states it can take. */
export interface EntityPick { readonly entity_id: string; readonly name: string; readonly options?: readonly string[] }

/** One entity a recipe asks for: filled under `key` in `GalleryInputs.entities`, from these domains. */
export interface EntityInput {
  readonly key: string;
  readonly label: string;
  /** What "Pick …" asks for: "a camera". */
  readonly noun: string;
  /** Empty: any entity. */
  readonly domains: readonly string[];
  /** May be left empty; the page lists it under "Optional". */
  readonly optional?: true;
  /** Object-id suffixes to look for once the anchor is picked: a bare suffix is tried in each of `domains`, a
   * "domain.suffix" only in that domain. On the anchor, the status suffixes stripped to find the shared prefix. */
  readonly prefill?: readonly string[];
  /** The picker the others are prefilled from (galleryPrefill.ts). */
  readonly anchor?: true;
}

export interface GalleryInputs {
  readonly team: TeamPick | null;
  readonly player: PlayerKey | null;
  /** A saved source's id. */
  readonly source: string | null;
  /** 24-hour "HH:MM". */
  readonly start: string;
  readonly end: string;
  /** How many minutes before an event the next-up chip appears: `MIN_LEAD_MIN` to `MAX_LEAD_MIN`. */
  readonly lead_min: number;
  /** The entities an `entity` recipe asks for, by `EntityInput.key`. */
  readonly entities: Readonly<Record<string, EntityPick | null>>;
  /** The states a card recipe's rule plays in; null: its preset, narrowed to the anchor's options. */
  readonly states: readonly string[] | null;
  readonly unit: TemperatureUnit;
}

export type BuildResult = { readonly settings: RulesSettings } | { readonly blocked: string };

export interface Recipe {
  readonly id: string;
  readonly title: string;
  readonly blurb: string;
  readonly group: RecipeGroup;
  readonly inputs: readonly InputKind[];
  /** The entity pickers of an `entity` recipe, in order. */
  readonly entityInputs?: readonly EntityInput[];
  /** A rule on the anchor entity's state: the page shows its states as an editable list under `label`. */
  readonly stateInput?: { readonly label: string; readonly preset: readonly string[] };
  /** Can be added again (another team, another window); never shown as "Added". */
  readonly repeatable: boolean;
  /** Applying it again changes nothing, so one already applied never blocks a save. */
  readonly reapplies?: true;
  /** Its entity inputs may not name the same entity twice. */
  readonly distinct?: true;
  /** How many of each list it appends to, for the capacity check. */
  readonly adds: Readonly<{ activities?: number; sources?: number; rules?: number }>;
  /** Already in the settings (for Now Playing, for the selected player). */
  readonly added: (settings: RulesSettings, inputs?: GalleryInputs) => boolean;
  /** Nothing is left for this recipe to create: a one-off that exists. Now Playing: every player has its rule. */
  readonly done: (settings: RulesSettings, inputs: GalleryInputs, ctx: GalleryContext) => boolean;
  readonly build: (settings: RulesSettings, inputs: GalleryInputs) => BuildResult;
}

export interface GalleryContext {
  /** Apple TVs and Home Assistant media players a Now Playing recipe can use. */
  readonly players: readonly PlayerKey[];
  readonly haConnected: boolean;
}

export const DEFAULT_WINDOW = { start: '07:00', end: '09:00' } as const;
const RAIN_NEAR_MIN = 15;
const WEEKDAYS = ['mon', 'tue', 'wed', 'thu', 'fri'] as const;
const NOW_PLAYING_NAME = 'Now Playing';
const HHMM = /^(?:[01]\d|2[0-3]):[0-5]\d$/;
/** The server reserves this id for the web UI's create routes (director/settings.py NEW_ID). */
const RESERVED_IDS: readonly string[] = ['new'];
const SLUG_BASE_MAX = 60 - 4; // director/rules.py SLUG_MAX less the room for a "-NN" suffix

const LIST_LIMITS = {
  activities: { max: MAX_ACTIVITIES, noun: 'Activities' },
  sources: { max: MAX_SOURCES, noun: 'Sources' },
  rules: { max: MAX_RULES, noun: 'Rules' },
} as const;
type ListName = keyof typeof LIST_LIMITS;
const LIST_ORDER: readonly ListName[] = ['activities', 'sources', 'rules'];

const listOf = (s: RulesSettings, name: ListName): readonly unknown[] => s[name] ?? [];
const NO_SOURCE = 'Add a source first: a rule needs something to play.';
const NO_HA = 'Home Assistant isn’t connected.'; // api.ts ERROR_TEXT.ha_unavailable
const NO_CALENDAR = 'Add a calendar first: the agenda reads your calendars (Settings).';
const NO_PLAYER = 'Pair an Apple TV in Settings or connect Home Assistant to use this.';

/** The id the server will give a new item named `name` (director/rules.py slugify), for ASCII names. */
export function predictNewId(name: string, taken: readonly string[], fallback = 'item'): string {
  const base = name.toLowerCase().replace(/[^a-z0-9]+/g, '-').slice(0, SLUG_BASE_MAX).replace(/^-+|-+$/g, '') || fallback;
  const used = new Set([...taken, ...RESERVED_IDS]);
  if (!used.has(base)) return base;
  let n = 2;
  while (used.has(`${base}-${n}`)) n += 1;
  return `${base}-${n}`;
}

const sourceIds = (s: RulesSettings): string[] => s.sources.flatMap((src) => (src.id === null ? [] : [src.id]));

/** The source a rule recipe starts on: the first stream (camera), else the first source of any kind. */
export function defaultSource(s: RulesSettings): string | null {
  const saved = s.sources.filter((src) => src.id !== null);
  return (saved.find((src) => src.kind === 'stream') ?? saved[0])?.id ?? null;
}

const hasNowPlayingRule = (s: RulesSettings, player: PlayerKey): boolean =>
  s.rules.some((r) => r.trigger.type === 'now_playing' && samePlayer(r.trigger, player));

const hasNowPlayingActivity = (s: RulesSettings, player: PlayerKey): boolean => hasActivity(npEntity(player))(s);

/** The first player without a Now Playing rule yet, else the first without its pill, else the first. */
export const initialInputs = (s: RulesSettings, players: readonly PlayerKey[], unit: TemperatureUnit = 'fahrenheit'): GalleryInputs => ({
  team: null, player: players.find((p) => !hasNowPlayingRule(s, p)) ?? players.find((p) => !hasNowPlayingActivity(s, p)) ?? players[0] ?? null, source: defaultSource(s), ...DEFAULT_WINDOW,
  lead_min: DEFAULT_LEAD_MIN, entities: {}, states: null, unit,
});

const clip = (text: string, room: number): string => text.slice(0, MAX_NAME_LENGTH - room);

const full = (s: RulesSettings, adds: Recipe['adds']): string | null => {
  const name = LIST_ORDER.find((n) => listOf(s, n).length + (adds[n] ?? 0) > LIST_LIMITS[n].max);
  return name ? `${LIST_LIMITS[name].noun} are full (${LIST_LIMITS[name].max}). Remove one to add this.` : null;
};

/** Why something that appends `adds` and asks for `inputs` can't be added to these settings at all, whatever the
 * inputs' values; null when it can. */
export function blockedFor(s: RulesSettings, adds: Recipe['adds'], inputs: readonly InputKind[], ctx: GalleryContext): string | null {
  const reason = full(s, adds);
  if (reason) return reason;
  if (inputs.includes('source') && defaultSource(s) === null) return NO_SOURCE;
  if (inputs.includes('calendar') && calendarCount((s.calendars ?? []).length, s.calendar_sources ?? []) === 0) return NO_CALENDAR;
  if (inputs.includes('player') && ctx.players.length === 0 && !ctx.haConnected) return NO_PLAYER;
  if (inputs.includes('entity') && !ctx.haConnected) return NO_HA;
  return null;
}

export const blockedReason = (s: RulesSettings, recipe: Recipe, ctx: GalleryContext): string | null =>
  blockedFor(s, recipe.adds, recipe.inputs, ctx);

const domainOf = (entityId: string): string => entityId.split('.')[0] ?? '';

const validEntity = (input: EntityInput, pick: EntityPick | null | undefined): boolean =>
  pick != null && (input.domains.length === 0 || input.domains.includes(domainOf(pick.entity_id)));

/** The first entity input that stops a build: a required one without a valid pick, or any pick outside its domains. */
export const missingEntity = (wanted: readonly EntityInput[], entities: GalleryInputs['entities']): EntityInput | undefined =>
  wanted.find((e) => (e.optional && entities[e.key] == null ? false : !validEntity(e, entities[e.key])));

/** What `build` can know without the player list: capacity, then each input the recipe asks for. */
function missingInput(s: RulesSettings, recipe: Recipe, inputs: GalleryInputs): string | null {
  // A one-off already there (a conflict rebase can find it was added elsewhere meanwhile) is never added twice.
  if (!recipe.repeatable && !recipe.reapplies && recipe.added(s, inputs)) return `${recipe.title} is already added.`;
  const reason = full(s, recipe.adds);
  if (reason) return reason;
  if (recipe.inputs.includes('source') && defaultSource(s) === null) return NO_SOURCE;
  if (recipe.inputs.includes('calendar') && calendarCount((s.calendars ?? []).length, s.calendar_sources ?? []) === 0) return NO_CALENDAR;
  if (recipe.inputs.includes('team') && inputs.team === null) return 'Pick a team.';
  if (recipe.inputs.includes('player') && inputs.player === null) return 'Pick a player.';
  if (recipe.inputs.includes('source') && !sourceIds(s).includes(inputs.source ?? '')) return 'Pick a source.';
  const wanted = missingEntity(recipe.entityInputs ?? [], inputs.entities);
  if (wanted) return `Pick ${wanted.noun}.`;
  if (recipe.distinct) {
    const picked = (recipe.entityInputs ?? []).flatMap((e) => inputs.entities[e.key]?.entity_id ?? []);
    if (new Set(picked).size !== picked.length) return 'Each item needs a different entity.';
  }
  if (recipe.stateInput && recipeStates(recipe, inputs).length === 0) return 'Pick at least one state.';
  if (recipe.inputs.includes('window')) {
    if (!HHMM.test(inputs.start) || !HHMM.test(inputs.end)) return 'Pick a start and end time.';
    if (inputs.start === inputs.end) return 'Start and end must differ.';
  }
  if (recipe.inputs.includes('lead') && !(Number.isInteger(inputs.lead_min) && inputs.lead_min >= MIN_LEAD_MIN && inputs.lead_min <= MAX_LEAD_MIN)) {
    return `Pick a lead time from ${MIN_LEAD_MIN} to ${MAX_LEAD_MIN} minutes.`;
  }
  return null;
}

const append = <K extends 'activities' | 'sources' | 'rules'>(s: RulesSettings, key: K, items: readonly NonNullable<RulesSettings[K]>[number][]): RulesSettings =>
  ({ ...s, [key]: [...(s[key] ?? []), ...items] });

/** New items go in front, so a pop-up outranks the rules that are already there (rule order is priority). */
const prepend = (s: RulesSettings, key: 'rules', items: readonly Rule[]): RulesSettings => ({ ...s, [key]: [...items, ...s[key]] });

const newActivity = (name: string, entity: string, template: Activity['template']): Activity =>
  ({ id: null, name, enabled: true, entity, template, active_when: null });

const newRule = (name: string, source_id: string, trigger: Rule['trigger'], mode: Rule['mode'] = 'takeover', active_hours: Rule['active_hours'] = null): Rule =>
  ({ id: null, name, enabled: true, source_id, trigger, active_hours, mode });

const AGENDA_NAME = 'Today’s agenda';
const AGENDA_CARD: Card = { title: 'Up Next', fields: [], highlight_field: null, image_entity: null, map: null, layout: 'agenda' };
/** Plays while the agenda has events left: the poller's state is the count of those, so "above 0" is the whole condition. */
const AGENDA_TRIGGER: Rule['trigger'] = { type: 'ha_state', entity_id: AGENDA_TODAY, match: { above: 0 }, hold_after_min: 0, max_min: null };
const isAgendaRule = (r: Rule): boolean => r.trigger.type === 'ha_state' && r.trigger.entity_id === AGENDA_TODAY;

const BRIEFING_NAME = 'Morning briefing';
const EVERY_DAY = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'] as const;
const BRIEFING_ITEMS: readonly EntityInput[] = [1, 2, 3].map((n) =>
  ({ key: `home${n}`, label: `Home item ${n}`, noun: 'an item', domains: [], optional: true }));

const hasCard = (s: RulesSettings, layout: Card['layout']): boolean => s.sources.some((src) => src.kind === 'card' && src.card.layout === layout);

/** An enabled rule that plays an agenda card. */
const playsAgendaCard = (s: RulesSettings) => (r: Rule): boolean =>
  r.enabled && s.sources.some((src) => src.id === r.source_id && src.kind === 'card' && src.card.layout === 'agenda');

const briefingCard = (i: GalleryInputs): Card => ({
  title: BRIEFING_NAME, fields: [], highlight_field: null, image_entity: null, map: null, layout: 'briefing',
  briefing: {
    temperature_unit: i.unit,
    items: BRIEFING_ITEMS.flatMap(({ key }) => {
      const pick = i.entities[key];
      return pick ? [{ entity_id: pick.entity_id, label: defaultLabel(pick) }] : [];
    }),
  },
});

/** Goes right after the leading camera pop-ups, so a pop-up still outranks it and it outranks everything else. */
function insertAfterPopUps(s: RulesSettings, rule: Rule): RulesSettings {
  const at = s.rules.findIndex((r) => r.trigger.type !== 'ha_event');
  const i = at < 0 ? s.rules.length : at;
  return { ...s, rules: [...s.rules.slice(0, i), rule, ...s.rules.slice(i)] };
}

const anchorOf = (recipe: Recipe, i: GalleryInputs): EntityPick | null => {
  const key = recipe.entityInputs?.find((e) => e.anchor)?.key;
  return key === undefined ? null : i.entities[key] ?? null;
};

/** The states a card recipe's rule plays in: the user's list, else the preset the anchor entity can take. */
export function recipeStates(recipe: Recipe, i: GalleryInputs): readonly string[] {
  if (!recipe.stateInput) return [];
  return i.states ?? withinOptions(recipe.stateInput.preset, anchorOf(recipe, i)?.options);
}

const hasActivity = (entity: string) => (s: RulesSettings): boolean => (s.activities ?? []).some((a) => a.entity === entity);

const GOLDEN_HOUR = DEFAULT_TRIGGERS.sun as SunTrigger;
const isGoldenHour = (r: Rule): boolean =>
  r.trigger.type === 'sun' && r.trigger.event === GOLDEN_HOUR.event
  && r.trigger.start_offset_min === GOLDEN_HOUR.start_offset_min && r.trigger.end_offset_min === GOLDEN_HOUR.end_offset_min;

/** The saved stream source that already shows this camera, if any. */
const streamFor = (s: RulesSettings, cameraEntity: string): StreamSource | undefined =>
  s.sources.find((src): src is StreamSource => src.kind === 'stream' && src.id !== null && src.camera_entity === cameraEntity);

const entityOf = (i: GalleryInputs, key: string): EntityPick => i.entities[key] as EntityPick;

/** A camera pop-up: the camera's stream source (the saved one, else a new one named after it) and, at the top of the
 * rules, an `ha_event` rule on `trigger` that plays it. */
function addPopUp(s: RulesSettings, camera: EntityPick, trigger: EntityPick, eventTypes: readonly string[] | null): RulesSettings {
  const saved = streamFor(s, camera.entity_id);
  const name = clip(camera.name, 0);
  const sourceId = saved?.id ?? predictNewId(name, sourceIds(s));
  const stream: Source = { id: null, name, kind: 'stream', camera_entity: camera.entity_id, crop: null, clock: true };
  const rule = newRule(clip(trigger.name, 0), sourceId,
    { type: 'ha_event', entity_id: trigger.entity_id, event_types: eventTypes, show_for_s: DEFAULT_SHOW_FOR_S });
  return prepend(saved ? s : append(s, 'sources', [stream]), 'rules', [rule]);
}

const CAMERA_INPUT: EntityInput = { key: 'camera', label: 'Camera', noun: 'a camera', domains: ['camera'] };

const samePlayer = (a: PlayerKey, b: PlayerKey): boolean =>
  a.device_id !== undefined ? a.device_id === b.device_id : a.entity_id === b.entity_id;

/** Builds a recipe from a `build` that only runs once its inputs are known to be present. */
const recipe = (
  def: Omit<Recipe, 'build' | 'done'> & {
    readonly done?: Recipe['done'];
    readonly make: (s: RulesSettings, i: GalleryInputs) => RulesSettings;
  },
): Recipe => {
  const { make, done, ...rest } = def;
  const self: Recipe = {
    ...rest,
    done: done ?? ((s, i) => !rest.repeatable && rest.added(s, i)),
    build: (s, inputs) => {
      const blocked = missingInput(s, self, inputs);
      return blocked ? { blocked } : { settings: make(s, inputs) };
    },
  };
  return self;
};

interface CardRecipeDef {
  readonly id: string;
  readonly title: string;
  readonly blurb: string;
  readonly roles: readonly EntityInput[];
  readonly preset: readonly string[];
  /** The card's name when the anchor's name gives none. */
  readonly fallback: string;
  readonly card: (title: string, i: GalleryInputs) => Card;
  /** When the rule ends by the clock rather than the sensor (a delivery ETA), or null to leave it to the sensor. */
  readonly expires?: (i: GalleryInputs) => Expiry | null;
  readonly mode: NonNullable<Rule['mode']>;
  /** Where the rule goes in the list. */
  readonly place: (s: RulesSettings, rule: Rule) => RulesSettings;
}

/** A card source named after the anchor entity, and an ha_state rule that plays it while the anchor is in one of the
 * recipe's states. The anchor and the other required roles are checked by `missingInput` before `make` runs. */
const cardRecipe = (def: CardRecipeDef): Recipe => {
  const self: Recipe = recipe({
    id: def.id, title: def.title, blurb: def.blurb, group: 'Cards', inputs: ['entity'], repeatable: true, adds: { sources: 1, rules: 1 },
    entityInputs: def.roles, stateInput: { label: 'Plays while it’s', preset: def.preset },
    added: () => false,
    make: (s, i) => {
      const anchor = anchorOf(self, i) as EntityPick;
      const name = clip(cardName(anchor, def.fallback), 0);
      const sourceId = predictNewId(name, sourceIds(s));
      const source: Source = { id: null, name, kind: 'card', card: def.card(name, i) };
      const trigger: Rule['trigger'] = {
        type: 'ha_state', entity_id: anchor.entity_id, match: { any_of: recipeStates(self, i) }, hold_after_min: DEFAULT_HOLD_MIN, max_min: null,
        ...(def.expires ? { expires: def.expires(i) } : {}),
      };
      return def.place(append(s, 'sources', [source]), newRule(name, sourceId, trigger, def.mode));
    },
  });
  return self;
};

// `team` and `source` are checked non-null by `missingInput` before any `make` runs.
const teamOf = (i: GalleryInputs): TeamPick => i.team as TeamPick;
const sourceOf = (i: GalleryInputs): string => i.source as string;
const sportsId = (t: TeamPick): string => sportsEntity(t.league, t.id);

export const RECIPES: readonly Recipe[] = [
  recipe({
    id: 'doorbell-popup', title: 'Doorbell pop-up', group: 'Rules', inputs: ['entity'], repeatable: true, adds: { sources: 1, rules: 1 },
    entityInputs: [CAMERA_INPUT, { key: 'doorbell', label: 'Doorbell', noun: 'a doorbell', domains: ['event', 'binary_sensor'] }],
    blurb: 'Show a camera for 30 seconds when the doorbell rings, then go back.',
    added: () => false,
    make: (s, i) => addPopUp(s, entityOf(i, 'camera'), entityOf(i, 'doorbell'), null),
  }),
  recipe({
    id: 'camera-person-popup', title: 'Someone at the camera', group: 'Rules', inputs: ['entity'], repeatable: true, adds: { sources: 1, rules: 1 },
    entityInputs: [CAMERA_INPUT, { key: 'detection', label: 'Detection', noun: 'a detection entity', domains: ['event'] }],
    blurb: 'Show a camera for 30 seconds when it sees a person, then go back.',
    added: () => false,
    make: (s, i) => addPopUp(s, entityOf(i, 'camera'), entityOf(i, 'detection'), ['person']),
  }),
  recipe({
    id: 'team-games', title: 'Team games', group: 'Cards', inputs: ['team'], repeatable: true, adds: { activities: 1 },
    blurb: 'A live score beside the clock while your team plays, then the final.',
    added: () => false,
    make: (s, i) => append(s, 'activities', [newActivity(clip(teamOf(i).name, 0), sportsId(teamOf(i)), { type: 'score', note_attribute: null })]),
  }),
  recipe({
    id: 'rain', title: 'Rain in the next hour', group: 'Cards', inputs: [], repeatable: false, adds: { activities: 1 },
    blurb: 'A rain pill beside the clock when rain is on the way. No Home Assistant needed.',
    added: hasActivity(WEATHER_RAIN),
    make: (s) => append(s, 'activities', [newActivity('Rain', WEATHER_RAIN, DEFAULT_TEMPLATES.rain)]),
  }),
  recipe({
    id: 'alerts', title: 'Severe weather alerts', group: 'Cards', inputs: [], repeatable: false, adds: { activities: 1 },
    blurb: 'National Weather Service alerts of Moderate or worse for your home. US only.',
    added: hasActivity(NWS_ALERTS),
    make: (s) => append(s, 'activities', [newActivity('Weather alerts', NWS_ALERTS, { type: 'alert', min_severity: 'Moderate' })]),
  }),
  recipe({
    id: 'now-playing', title: 'Now Playing', group: 'Cards', inputs: ['player'], repeatable: false, adds: { sources: 1, rules: 1 },
    blurb: 'Show what an Apple TV or Home Assistant player is playing, while it plays.',
    added: (s, i) => i?.player != null && hasNowPlayingRule(s, i.player),
    done: (s, _i, ctx) => ctx.players.length > 0 && ctx.players.every((p) => hasNowPlayingRule(s, p)),
    make: (s, i) => {
      const player = i.player as PlayerKey;
      const key: PlayerKey = player.device_id !== undefined ? { device_id: player.device_id } : { entity_id: player.entity_id as string };
      const source: Source = { id: null, name: NOW_PLAYING_NAME, kind: 'now_playing', now_playing: key };
      const sourceId = predictNewId(NOW_PLAYING_NAME, sourceIds(s));
      const trigger = { type: 'now_playing', ...key, apps: [], hold_after_min: DEFAULT_HOLD_MIN, max_min: null } as Rule['trigger'];
      return append(append(s, 'sources', [source]), 'rules', [newRule(NOW_PLAYING_NAME, sourceId, trigger)]);
    },
  }),
  recipe({
    id: 'now-playing-activity', title: 'Now Playing activity', group: 'Cards', inputs: ['player'], repeatable: false, adds: { activities: 1 },
    blurb: 'A small Now Playing pill beside the clock over other scenes while the player plays or is paused.',
    added: (s, i) => i?.player != null && hasActivity(npEntity(i.player))(s),
    done: (s, _i, ctx) => ctx.players.length > 0 && ctx.players.every((p) => hasActivity(npEntity(p))(s)),
    make: (s, i) => append(s, 'activities', [newActivity('Now playing', npEntity(i.player as PlayerKey), DEFAULT_TEMPLATES.now_playing)]),
  }),
  recipe({
    id: 'rain-near', title: 'Camera when rain is near', group: 'Rules', inputs: ['source'], repeatable: false, adds: { rules: 1 },
    blurb: 'Show a source when rain is due within 15 minutes.',
    added: (s) => s.rules.some((r) => r.trigger.type === 'weather' && r.trigger.condition === 'rain_within' && r.trigger.within_min === RAIN_NEAR_MIN),
    make: (s, i) => append(s, 'rules', [newRule('Rain is near', sourceOf(i),
      { type: 'weather', condition: 'rain_within', within_min: RAIN_NEAR_MIN, hold_after_min: DEFAULT_HOLD_MIN, max_min: null })]),
  }),
  recipe({
    id: 'golden-hour', title: 'Golden hour', group: 'Rules', inputs: ['source'], repeatable: false, adds: { rules: 1 },
    blurb: 'Show a source from 45 minutes before sunset until 15 minutes after.',
    added: (s) => s.rules.some(isGoldenHour),
    make: (s, i) => append(s, 'rules', [newRule('Golden hour', sourceOf(i), { ...GOLDEN_HOUR })]),
  }),
  recipe({
    id: 'weekday-mornings', title: 'Weekday mornings', group: 'Rules', inputs: ['source', 'window'], repeatable: true, adds: { rules: 1 },
    blurb: 'Show a source Monday to Friday between two times.',
    added: () => false,
    make: (s, i) => append(s, 'rules', [newRule('Weekday mornings', sourceOf(i), { type: 'schedule', days: [...WEEKDAYS], start: i.start, end: i.end })]),
  }),
  recipe({
    id: 'team-live', title: 'Team game is live', group: 'Rules', inputs: ['team', 'source'], repeatable: true, adds: { rules: 1 },
    blurb: 'Show a source while your team’s game is on.',
    added: () => false,
    make: (s, i) => append(s, 'rules', [newRule(`${clip(teamOf(i).name, 5)} game`, sourceOf(i), { type: 'sports', team: sportsId(teamOf(i)) })]),
  }),
  recipe({
    id: 'morning-briefing', title: BRIEFING_NAME, group: 'Cards', inputs: ['window', 'unit'], repeatable: false, adds: { sources: 1, rules: 1 },
    entityInputs: BRIEFING_ITEMS, distinct: true,
    blurb: 'The weather, the next three days and today’s events, on the HomeView between two times.',
    added: (s) => hasCard(s, 'briefing'),
    make: (s, i) => {
      const source: Source = { id: null, name: BRIEFING_NAME, kind: 'card', card: briefingCard(i) };
      const rule = newRule(BRIEFING_NAME, predictNewId(BRIEFING_NAME, sourceIds(s)),
        { type: 'schedule', days: [...EVERY_DAY], start: i.start, end: i.end }, 'rotate');
      return insertAfterPopUps(append(s, 'sources', [source]), rule);
    },
  }),
  recipe({
    id: 'agenda-rule-off', title: 'Turn off the agenda rule', group: 'Rules', inputs: [], repeatable: false, reapplies: true, adds: {},
    blurb: 'Stop playing the agenda card. The card and its rule are kept.',
    added: (s) => !s.rules.some(playsAgendaCard(s)),
    // A briefing card already there means the choice was made when it was added.
    done: (s) => !s.rules.some(playsAgendaCard(s)) || hasCard(s, 'briefing'),
    make: (s) => ({ ...s, rules: s.rules.map((r) => (playsAgendaCard(s)(r) ? { ...r, enabled: false } : r)) }),
  }),
  recipe({
    id: 'agenda-today', title: AGENDA_NAME, group: 'Cards', inputs: ['calendar', 'window'], repeatable: false, adds: { sources: 1, rules: 1 },
    blurb: 'What is left on your calendars today, on the HomeView between two times, until the last event ends.',
    added: (s) => s.rules.some(isAgendaRule),
    make: (s, i) => {
      const sourceId = predictNewId(AGENDA_NAME, sourceIds(s));
      const source: Source = { id: null, name: AGENDA_NAME, kind: 'card', card: AGENDA_CARD };
      const rule = newRule(AGENDA_NAME, sourceId, AGENDA_TRIGGER, 'rotate', { start: i.start, end: i.end });
      return append(append(s, 'sources', [source]), 'rules', [rule]);
    },
  }),
  recipe({
    id: 'next-up', title: 'Next up', group: 'Cards', inputs: ['calendar', 'lead'], repeatable: false, adds: { activities: 1 },
    blurb: 'A small chip beside the clock that counts down to your next event, and says Now while it is on.',
    added: hasActivity(AGENDA_TODAY),
    make: (s, i) => append(s, 'activities', [newActivity('Next up', AGENDA_TODAY, { type: 'calendar', lead_min: i.lead_min })]),
  }),
  cardRecipe({
    id: 'delivery-card', title: 'Delivery card', blurb: 'Track a food order on the HomeView while it’s on its way.',
    roles: DELIVERY_ROLES, preset: DELIVERY_STATES, fallback: 'Delivery', card: deliveryCard, expires: deliveryExpiry, mode: 'takeover',
    place: insertAfterPopUps,
  }),
  cardRecipe({
    id: 'progress-card', title: 'Progress card', blurb: 'Show a 3D print or an appliance’s progress while it runs.',
    roles: PROGRESS_ROLES, preset: PROGRESS_STATES, fallback: 'Progress', card: progressCard, mode: 'rotate',
    place: (s, rule) => append(s, 'rules', [rule]),
  }),
];

export const recipeById = (id: string): Recipe | undefined => RECIPES.find((r) => r.id === id);
