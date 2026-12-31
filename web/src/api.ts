// Typed client for the director API. Mirrors the director API contract.

export interface Size { readonly w: number; readonly h: number }
export interface CropSquare { readonly x: number; readonly y: number; readonly size: number }

export interface WindowSpan { start: string; end: string }

export type DirectorState =
  | 'idle' | 'starting' | 'playing' | 'retrying' | 'backoff_today' | 'halted' | 'unconfigured' | 'setup';

/** unconfigured: no receiver yet; setup: the wizard has it; halted: it rejected the pairing. */
export type ReceiverStatus = 'unconfigured' | 'setup' | 'ready' | 'halted';

export type BackoffCause =
  | 'skipped'
  | 'stopped'
  | 'receiver_stopped'
  | 'taken_over'
  | 'receiver_busy'
  | 'retries_exhausted';

export interface LastShow {
  ended_at: string;
  /** window_closed, stopped, receiver_stopped, taken_over, connection_lost, error, ... */
  reason: string;
  rule_id?: string | null;
  source_id?: string | null;
}

// ---- v3: sources and rules ----------------

export type Day = 'mon' | 'tue' | 'wed' | 'thu' | 'fri' | 'sat' | 'sun';
export type SunEvent = 'sunrise' | 'sunset' | 'golden_hour_morning' | 'golden_hour_evening';

export interface SunTrigger {
  readonly type: 'sun';
  readonly event: SunEvent;
  readonly start_offset_min: number;
  readonly end_offset_min: number;
}

export interface ScheduleTrigger {
  readonly type: 'schedule';
  readonly days: readonly Day[];
  /** 24-hour "HH:MM" in the location's zone. */
  readonly start: string;
  readonly end: string;
}

/** Exactly one comparison; any_of matches any listed state; above/below are strict and numeric. */
export type Match =
  | { readonly equals: string }
  | { readonly any_of: readonly string[] }
  | { readonly above: number }
  | { readonly below: number };

/** End the show `after_min` minutes after the moment a timestamp entity (or one of its attributes) holds, read live.
 * A missing or unreadable timestamp never expires it. */
export interface Expiry {
  readonly entity: string;
  readonly attribute: string | null;
  readonly after_min: number;
}

export interface HaStateTrigger {
  readonly type: 'ha_state';
  readonly entity_id: string;
  readonly match: Match;
  readonly hold_after_min: number;
  readonly max_min: number | null;
  /** Absent on rules saved before it existed; the server leaves it out when unset. */
  readonly expires?: Expiry | null;
}

/** Exactly one of an Apple TV (`device_id`) or a Home Assistant media player (`entity_id`). */
export type PlayerKey =
  | { readonly device_id: string; readonly entity_id?: undefined }
  | { readonly entity_id: string; readonly device_id?: undefined };

/** While the player plays; `apps` empty = any app. For an Apple TV, `apps` are MRP bundle ids; for
 * an HA player, its app ids or app names. */
export type NowPlayingTrigger = PlayerKey & {
  readonly type: 'now_playing';
  readonly apps: readonly string[];
  readonly hold_after_min: number;
  readonly max_min: number | null;
};

export type WeatherCondition = 'alert' | 'raining' | 'rain_within';
export type WeatherSeverity = 'moderate' | 'severe' | 'extreme';

/** A built-in weather source, no Home Assistant needed. Only the field a condition uses is present:
 * `min_severity` for `alert`, `within_min` (5 to 60) for `rain_within`. */
export type WeatherTrigger = {
  readonly type: 'weather';
  readonly hold_after_min: number;
  readonly max_min: number | null;
} & (
  | { readonly condition: 'alert'; readonly min_severity: WeatherSeverity; readonly within_min?: undefined }
  | { readonly condition: 'raining'; readonly min_severity?: undefined; readonly within_min?: undefined }
  | { readonly condition: 'rain_within'; readonly within_min: number; readonly min_severity?: undefined }
);

/** Active while the built-in team's game is live (not during the final linger); no hold or cap. */
export interface SportsTrigger { readonly type: 'sports'; readonly team: string }

/** A pop-up: an `event.*` entity firing (any type when `event_types` is null) or a `binary_sensor.*` turning on
 * shows the rule's source for `show_for_s` seconds (10 to 600). `event_types` is null on a binary_sensor. */
export interface HaEventTrigger {
  readonly type: 'ha_event';
  readonly entity_id: string;
  readonly event_types: readonly string[] | null;
  readonly show_for_s: number;
}

export type Trigger = SunTrigger | ScheduleTrigger | HaStateTrigger | NowPlayingTrigger | WeatherTrigger | SportsTrigger | HaEventTrigger;
export type TriggerType = Trigger['type'];

export interface ActiveHours { readonly start: string; readonly end: string }

/** `id` is null for an item the server hasn't saved yet; the server assigns a slug.
 *  The video is exactly one of `url` or `camera_entity` (a camera.* entity, pulled through Home
 *  Assistant); the server sends only the one that is set. */
export interface StreamSource {
  readonly id: string | null;
  readonly name: string;
  readonly kind: 'stream';
  readonly url?: string;
  readonly camera_entity?: string;
  readonly crop: CropSquare | null;
  /** A progress card drawn as a frosted panel over the video; absent: none. */
  readonly overlay?: StreamOverlay | null;
  /** The shared header's clock; the server omits it when on, and off leaves the header empty. */
  readonly clock?: boolean;
  /** Which edge of the video the header sits on; the server omits it at top. Not with an overlay. */
  readonly header_position?: 'top' | 'bottom';
}

export interface StreamOverlay { readonly card: Card }

/** One line on a card: the entity's state, or the named attribute. */
export interface CardField {
  readonly label: string;
  readonly entity_id: string;
  readonly attribute: string | null;
}

export interface CardMap { readonly tracker_entity: string }

export type CardLayout = 'info' | 'delivery' | 'progress' | 'agenda' | 'event' | 'briefing';
export type DeliveryPhase = 'preparing' | 'picking_up' | 'on_the_way' | 'nearby' | 'at_door';
export type DeliveryRole = 'status' | 'eta' | 'origin' | 'pin';

/** Which field plays each part on the delivery card, by index into `fields`. The server needs
 *  `status` and `eta`; a draft may hold null while the user picks. */
export type DeliveryRoles = { readonly [R in DeliveryRole]: number | null };

export interface DeliveryCard {
  readonly roles: DeliveryRoles;
  /** Order-status value (the entity's raw state) -> the phase it means. */
  readonly status_phases: Readonly<Record<string, DeliveryPhase>>;
}

/** Which field plays each part on the progress card, by index into `fields`. The server needs
 *  `end`; a draft may hold null while the user picks. */
export interface ProgressRoles {
  readonly end: number | null;
  readonly start: number | null;
  readonly percent: number | null;
  /** At most three, in order, never repeating a field. */
  readonly details: readonly number[];
}

export type EventType = 'birthday' | 'new_year';

/** What an event card celebrates. An unset `age` or `player` is absent. A saved card holds only its own type's keys
 *  (`new_year`: `entity` and `playback_delay_s`); a draft keeps both while the type is switched. */
export interface EventCard {
  readonly type: EventType;
  readonly name?: string;
  readonly age?: number | null;
  /** The player whose song the card shows. */
  readonly player?: PlayerKey | null;
  /** The fine print, shown in turn. Absent for none; a draft keeps blank lines as typed. */
  readonly messages?: readonly string[];
  /** New Year also celebrates while this entity is on; null for none. */
  readonly entity?: string | null;
  /** Seconds (0 to 30) between drawing a frame and seeing it; a draft holds null while the field is empty. */
  readonly playback_delay_s?: number | null;
}

export type TemperatureUnit = 'fahrenheit' | 'celsius';

/** A Home Assistant entity the briefing card lists. With no label its value shows alone. */
export interface BriefingItem {
  readonly entity_id: string;
  readonly label: string | null;
}

export interface BriefingCard {
  readonly temperature_unit: TemperatureUnit;
  /** At most three, never repeating an entity. */
  readonly items: readonly BriefingItem[];
}

export interface Card {
  readonly title: string;
  readonly fields: readonly CardField[];
  /** Index into `fields` of the one shown large, or null. */
  readonly highlight_field: number | null;
  readonly image_entity: string | null;
  /** A progress card's picture is cropped to this square of it, in the picture's pixels; absent or null: centred. */
  readonly image_crop?: CropSquare | null;
  readonly map: CardMap | null;
  /** Absent on an info card (the server omits it). */
  readonly layout?: CardLayout;
  readonly delivery?: DeliveryCard | null;
  readonly progress?: ProgressRoles | null;
  readonly event?: EventCard | null;
  readonly briefing?: BriefingCard | null;
}

/** Drawn by the director from Home Assistant; no URL and no crop. */
export interface CardSource {
  readonly id: string | null;
  readonly name: string;
  readonly kind: 'card';
  readonly card: Card;
  /** The shared header's clock; the server omits it when on, and off leaves the header empty. */
  readonly clock?: boolean;
}

/** Drawn by the director from what an Apple TV or HA media player is playing; no URL and no crop. */
export interface NowPlayingSource {
  readonly id: string | null;
  readonly name: string;
  readonly kind: 'now_playing';
  readonly now_playing: PlayerKey;
  /** The shared header's clock; the server omits it when on, and off leaves the header empty. */
  readonly clock?: boolean;
}

/** GET /api/ha-players/{entity_id}: a configured HA player's live state. `apps` are trigger values
 * (a bundle id when the player reports one, else the app name). */
export interface HaPlayer {
  readonly entity_id: string;
  readonly name: string | null;
  readonly status: 'connecting' | 'connected' | 'needs_repair';
  readonly play_state: string;
  readonly title: string | null;
  readonly artist: string | null;
  readonly app_id: string | null;
  readonly app_name: string | null;
  readonly apps: readonly AtvApp[];
}

export type Source = StreamSource | CardSource | NowPlayingSource;
export type SourceKind = Source['kind'];

/** The key is write-only: GET says whether one is stored; a PUT sets it, keeps it (omitted) or clears it (""). */
export interface MapTiles {
  readonly url_template: string;
  readonly attribution: string;
  readonly api_key_set?: boolean;
  readonly api_key?: string;
}

export type WeatherProvider = 'auto' | 'open-meteo';

/** The rain source. `pirate_weather_key` is write-only: GET says only whether one is set and its last characters. */
export interface WeatherSettings {
  readonly provider: WeatherProvider;
  readonly key_set?: boolean;
  readonly key_hint?: string | null;
  readonly pirate_weather_key?: string;
}

/** A ticked CalDAV calendar. `id` is derived from the URL by the director; a calendar just ticked has none yet. */
export interface PickedCalendar {
  readonly id?: string;
  readonly url: string;
  readonly name: string;
  readonly color: string | null;
}

/** An ICS link. The link is write-only: GET gives its `host`; a PUT sets `url` or, omitted, keeps the stored one. */
export interface IcsCalendar {
  readonly id: string | null;
  readonly kind: 'ics';
  readonly name: string;
  readonly host?: string;
  readonly url_set?: boolean;
  readonly url?: string;
}

/** A CalDAV account. The password is write-only, like the link above. */
export interface CalDavCalendarSource {
  readonly id: string | null;
  readonly kind: 'caldav';
  readonly name: string;
  readonly server: string;
  readonly username: string;
  readonly password_set?: boolean;
  readonly password?: string;
  readonly calendars: readonly PickedCalendar[];
}

export type CalendarSource = IcsCalendar | CalDavCalendarSource;

/** Without a password the director uses the stored one of `source_id`, for the same server and username only. */
export interface CalDavCheck {
  readonly server: string;
  readonly username: string;
  readonly password?: string;
  readonly source_id?: string;
}

export interface Rule {
  readonly id: string | null;
  readonly name: string;
  readonly enabled: boolean;
  readonly source_id: string;
  readonly trigger: Trigger;
  readonly active_hours: ActiveHours | null;
  /** "rotate" shares the screen with other rotating rules; absent means take-over (the server omits the default). */
  readonly mode?: RuleMode;
}

export type RuleMode = 'takeover' | 'rotate';

/** The text template's symbols (director/activities/model.py TEXT_SYMBOLS). */
export type ActivitySymbol = 'bell' | 'garage' | 'cloud_rain';

/** The alert template's minimum severity, most severe first (director/activities/model.py SEVERITY_ORDER). */
export type AlertSeverity = 'Extreme' | 'Severe' | 'Moderate' | 'Minor' | 'Unknown';

/** What an activity draws, by `type`; each carries only its own options. */
export type ActivityTemplate =
  | { readonly type: 'rain'; readonly attribute: string }
  /** `subtitle`: "state", "since_change" or "attribute:<name>". */
  | { readonly type: 'text'; readonly title: string; readonly subtitle: string; readonly symbol: ActivitySymbol }
  | { readonly type: 'score'; readonly note_attribute: string | null }
  /** NWS alerts for the home location; the entity is always `nws.alerts`. */
  | { readonly type: 'alert'; readonly min_severity: AlertSeverity }
  /** What a built-in player (an Apple TV or an HA media player) is playing; the entity is `now_playing.atv_<id>` or `now_playing.ha_<player>`. */
  | { readonly type: 'now_playing' }
  /** The next timed calendar event, `lead_min` (5 to 180) minutes ahead; the entity is always `agenda.today`. */
  | { readonly type: 'calendar'; readonly lead_min: number };

export type ActivityTemplateType = ActivityTemplate['type'];

/** A live activity: the island beside the header clock. A list in priority order; the first active one shows.
 * `id` is null until the server assigns one. `active_when` null means the template's own default condition. */
export interface Activity {
  readonly id: string | null;
  readonly name: string;
  readonly enabled: boolean;
  readonly entity: string;
  readonly template: ActivityTemplate;
  readonly active_when: HaStateTrigger | null;
}

/** The home: what the weather, the sun and every clock use. */
export interface Location {
  readonly lat: number;
  readonly lon: number;
  readonly tz: string;
}

/** Where the effective location comes from: the config file, or saved on the Settings page. */
export type LocationSource = 'config' | 'settings';

/** One result of a place search. */
export interface GeocodePlace extends Location {
  readonly name: string;
  readonly admin: string | null;
  readonly country: string | null;
}

/** One team of a league's list, as the director's ESPN cache gives it (sorted by name). */
export interface SportsTeam {
  readonly id: string;
  readonly abbr: string;
  readonly name: string;
  readonly logo: string | null;
}

/** Home Assistant's configured home; `tz` is null when it has no zone we can use. */
export interface HaHome {
  readonly lat: number;
  readonly lon: number;
  readonly tz: string | null;
}

/** Rules are in priority order: the first matching rule wins. */
export interface RulesSettings {
  readonly enabled: boolean;
  readonly retry_count: number;
  readonly sources: readonly Source[];
  readonly rules: readonly Rule[];
  readonly map_tiles: MapTiles;
  /** The App Store country app icons are looked up in: two lowercase letters. */
  readonly icon_storefront: string;
  /** Seconds each rotating rule holds the screen, 15 to 3600. The server omits the default (300). */
  readonly rotate_interval_s?: number;
  /** Live activities in priority order. The server omits the list while it is empty. */
  readonly activities?: readonly Activity[];
  /** Seconds each later active activity holds the compact beside the island, 5 to 60. The server omits the default (10). */
  readonly compact_rotate_s?: number;
  /** The saved override of the config's location. The server omits it while unset; null clears it on a save. */
  readonly location?: Location | null;
  /** The rain provider and key. The server omits it at the default (automatic, no key); absent keeps it on a save. */
  readonly weather?: WeatherSettings;
  /** The calendar entities the agenda and the next-up chip read, at most 10. The server omits the list while it is empty. */
  readonly calendars?: readonly string[];
  /** ICS links and CalDAV accounts. Omitted while empty; absent keeps them on a save, [] clears them. */
  readonly calendar_sources?: readonly CalendarSource[];
}

/** Where an app's shown icon comes from: an upload wins over the App Store; null shows the name alone. */
export type AppIconSource = 'upload' | 'itunes' | null;

export interface AppIcon {
  readonly bundle_id: string;
  readonly name: string | null;
  readonly source: AppIconSource;
}

export interface AppIconChange {
  readonly bundle_id: string;
  readonly source: AppIconSource;
  readonly removed?: boolean;
}

export type HaLink = 'connected' | 'disconnected' | 'unconfigured';

export interface RulesInfo {
  /** Null while no receiver is set up. */
  device_name: string | null;
  device_ip: string | null;
  output_size: Size | null;
  /** The effective location. */
  location: Location;
  location_source: LocationSource;
  /** The config file's location: what "Reset to config" restores. */
  location_default: Location;
  /** Known frame size per saved source id. */
  frame_sizes: Readonly<Record<string, Size | null>>;
  ha: HaLink;
  /** Home Assistant's host:port, when configured. */
  ha_host: string | null;
  /** What "Reset to default" restores. */
  map_tiles_default: { url_template: string; attribution: string };
  /** The config file supplies a tile key through an env var (never the key itself). */
  map_key_from_env: boolean;
  /** The rotation slot length in use: always the stored value. Kept for API compatibility. */
  rotate_interval_effective_s: number;
}

export interface RulesSettingsResponse {
  settings_version: number;
  settings: RulesSettings;
  info: RulesInfo;
  /** After a save that set a new Pirate Weather key: the test call's result. */
  weather_key_check?: 'ok' | 'unverified';
}

export interface CurrentShow {
  rule_id: string;
  rule_name: string;
  source_id: string;
  source_name: string;
  start: string;
  /** Null while an HA activation is open. */
  until: string | null;
  /** window: sun/schedule end; sensor: HA entity still matching; hold: it cleared; manual: Play now; rotation: this rule's slot. */
  until_kind: 'window' | 'sensor' | 'hold' | 'manual' | 'rotation';
  /** An HA rule's cap, if it has one. */
  max_until: string | null;
  /** Set while rotate rules take turns: `until` is then this slot's end. */
  rotation?: RotationStatus | null;
}

export interface RotationStatus {
  /** 1-based position among the rotating rules. */
  index: number;
  count: number;
  next_rule_id: string;
  slot_ends_at: string;
}

/** When an enabled rule can next start; null for an HA rule (waits on its sensor). */
export interface RuleOutlook { rule_id: string; at: string | null }

export interface SunDay {
  sunrise: string | null;
  sunset: string | null;
  golden_hour_morning: WindowSpan | null;
  golden_hour_evening: WindowSpan | null;
}

export interface NextRule {
  rule_id: string;
  rule_name: string;
  /** Null for an HA rule: "waiting on sensor". */
  at: string | null;
}

export interface HaEntity {
  entity_id: string;
  name: string;
  state: string;
  /** Attribute names a card field can show; absent for an ID typed by hand. */
  attributes?: readonly string[];
  /** What an event.* entity can fire, when it says; absent for any other entity. */
  event_types?: readonly string[];
  /** The states an enum sensor or select can take, when it says; absent otherwise. */
  options?: readonly string[];
}

export interface PausedState {
  skip_until: string | null;
  suppressed: Array<{ rule_id: string; rule_name: string; until: string }>;
}

export interface WeatherStatus {
  readonly alerts: 'ok' | 'waiting' | 'not_covered';
  readonly rain: 'ok' | 'waiting';
}

export interface Status {
  /** Why each listed calendar couldn't be loaded, by entity id, link id or `<account id>/<calendar id>`. */
  calendar_errors?: Readonly<Record<string, string>>;
  state: DirectorState;
  current_window: WindowSpan | null;
  next_window: WindowSpan | null;
  last_end_reason: string | null;
  retry_attempt: number;
  backoff_until: string | null;
  error: string | null;
  sunset_today: string;
  sunset_tomorrow: string;
  retry_at: string | null;
  session_started_at: string | null;
  last_show: LastShow | null;
  backoff_cause: BackoffCause | null;
  error_at: string | null;
  enabled: boolean;
  settings_version: number;
  version: string;
  current: CurrentShow | null;
  next: NextRule | null;
  ha: HaLink;
  /** Whether each built-in weather source can answer a weather rule right now. */
  weather: WeatherStatus;
  skip_until: string | null;
  paused: PausedState;
  receiver: ReceiverStatus;
  rules: RuleOutlook[];
  sun: { today: SunDay; tomorrow: SunDay };
}

/** A past period when a card's rule would have shown it; `end` is null while it is still going. */
export interface Moment {
  readonly rule_id: string;
  readonly rule_name: string;
  readonly start: string;
  readonly end: string | null;
}

export interface MomentsResponse {
  readonly moments: readonly Moment[];
  readonly retention_start: string | null;
}

export interface Snapshot {
  blob: Blob;
  sourceWidth: number;
  sourceHeight: number;
}

/** 422: field path -> message. */
export class InvalidSettingsError extends Error {
  constructor(readonly fields: Readonly<Record<string, string>>) {
    super('invalid settings');
    this.name = 'InvalidSettingsError';
  }
}

/** 409: settings changed elsewhere; `current` is the latest server state. */
export class StaleSettingsError<T = RulesSettingsResponse> extends Error {
  constructor(readonly current: T) {
    super('settings changed elsewhere');
    this.name = 'StaleSettingsError';
  }
}

/** 409 source_in_use: deleting a source that rules still play. */
export class SourceInUseError extends Error {
  constructor(readonly sourceId: string, readonly rules: readonly string[]) {
    super('source in use');
    this.name = 'SourceInUseError';
  }
}

export const UNREACHABLE = 'Can’t reach the director. Check that it’s running.';
/** A status request left unanswered this long counts as a failed poll: a powered-off host never refuses it. */
const STATUS_TIMEOUT_MS = 10_000;

/** The request never got an answer: fetch rejects with a TypeError on a network failure. */
const isUnreachable = (e: unknown): boolean =>
  e instanceof TypeError || (e instanceof DOMException && e.name === 'TimeoutError');

/** 415/5xx/other non-2xx; 504 on snapshot is a timeout. `code` is the server's error code, when it sent one. */
export class ApiError extends Error {
  constructor(readonly status: number, message: string, readonly code: string | null = null) {
    super(message);
    this.name = 'ApiError';
  }
}

// ---- receiver setup. No type here carries credentials.

/** GET /api/receiver: the receiver in use. */
export interface ReceiverInfo {
  readonly configured: boolean;
  readonly managed_by_config: boolean;
  readonly name: string | null;
  readonly ip: string | null;
  readonly model: string | null;
  readonly bind_ip: string | null;
  readonly client_name: string | null;
}

/** An AirPlay receiver the director found; `id` is its AirPlay identifier. */
export interface FoundReceiver {
  readonly id: string;
  readonly name: string;
  readonly model: string | null;
  readonly ip: string;
  readonly homeview: boolean;
}

export interface HostAddress {
  readonly ip: string;
  readonly interface: string;
  readonly same_network: boolean;
}

/** This director's private addresses; `fixed` is set when the config file pins the streaming address. */
export interface NetworkInfo {
  readonly addresses: readonly HostAddress[];
  readonly recommended: string | null;
  readonly fixed: string | null;
}

export interface TestStarted {
  readonly seconds: number;
  readonly bind_ip: string;
}

// ---- Apple TVs. No type here carries credentials.

export type AtvStatus = 'connected' | 'connecting' | 'needs_repair';
export type AtvProtocol = 'airplay' | 'companion';

export interface AtvApp { readonly bundle_id: string; readonly name: string }

/** What a connected Apple TV reports playing. */
export interface AtvPlaying {
  readonly play_state: string;
  readonly app_id: string | null;
  readonly app_name: string | null;
  readonly title: string | null;
  readonly series: string | null;
  readonly season: number | null;
  readonly episode: number | null;
  readonly artist: string | null;
  readonly has_artwork: boolean;
}

export interface AppleTv {
  readonly id: string;
  readonly name: string;
  readonly model: string | null;
  readonly address: string;
  readonly paired: { readonly airplay: boolean; readonly companion: boolean };
  readonly status: AtvStatus;
  /** Whole seconds to the next connect attempt, while it waits for one. */
  readonly retry_in_s: number | null;
  /** Null unless connected. */
  readonly now_playing: AtvPlaying | null;
  /** Apps seen playing on it, most recent first (the ids rules match on). */
  readonly recent_apps: readonly AtvApp[];
  readonly used_by: { readonly sources: readonly string[]; readonly rules: readonly string[] };
}

export interface AppleTvList { readonly devices: readonly AppleTv[]; readonly max: number }

/** An Apple TV the director found; `id` is its pyatv identifier, `added` that it's in the library. */
export interface FoundAppleTv {
  readonly id: string;
  readonly name: string;
  readonly model: string | null;
  readonly ip: string;
  readonly companion: boolean;
  readonly added: boolean;
}

export interface AtvPairResult {
  readonly done: boolean;
  readonly next: 'companion' | null;
  readonly device_id: string | null;
}

/** 409 in_use: sources and rules still name this Apple TV. */
export class AppleTvInUseError extends Error {
  constructor(readonly sources: readonly string[], readonly rules: readonly string[]) {
    super('Apple TV in use');
    this.name = 'AppleTvInUseError';
  }
}

const appIconPath = (bundleId: string): string => `/api/app-icons/${encodeURIComponent(bundleId)}`;

/** An app's shown icon as an <img> URL; a new `version` makes the browser fetch it again. */
export const appIconUrl = (bundleId: string, version: number): string => `${appIconPath(bundleId)}?v=${version}`;

/** The current artwork as a small JPEG; `version` (the playing title or hash) busts the browser cache. */
export const appleTvArtworkUrl = (id: string, version: string): string =>
  `/api/apple-tvs/${encodeURIComponent(id)}/artwork?v=${encodeURIComponent(version)}`;

/** A source's current frame as an <img> URL; a new `version` makes the browser fetch a new one. */
export const snapshotUrl = (sourceId: string, version: number): string =>
  `/api/snapshot?source_id=${encodeURIComponent(sourceId)}&v=${version}`;

export type Fetch = typeof fetch;

const ERROR_TEXT: Readonly<Record<string, string>> = {
  save_failed: 'The settings file couldn’t be written.',
  snapshot_failed: 'The source didn’t return a picture.',
  picture_failed: 'Home Assistant didn’t return a picture for that entity.',
  snapshot_timeout: 'The source didn’t answer in time.',
  unsupported_media_type: 'The request wasn’t JSON.',
  bad_json: 'The request couldn’t be read.',
  forbidden_host: 'This address isn’t allowed to use the director.',
  forbidden_origin: 'This page isn’t allowed to change settings.',
  not_found: 'Not found.',
  bad_body: 'The request had unexpected fields.',
  source_in_use: 'Rules still use this source.',
  unknown_source: 'That source no longer exists.',
  no_source: 'There’s no source to play.',
  source_id_required: 'Choose a source first.',
  ha_unavailable: 'Home Assistant isn’t connected.',
  no_preview: 'This source has no preview.',
  bad_domain: 'That entity domain isn’t valid.',
  query_too_long: 'The search is too long.',
  not_a_card: 'Only cards can be replayed.',
  replay_card_only: 'Only cards can be replayed.',
  no_replay: 'Replay isn’t available.',
  replay_failed: 'The replay frame didn’t draw.',
  at_future: 'That time hasn’t happened yet.',
  at_too_old: 'Home Assistant’s history doesn’t go back that far (30 days at most).',
  at_invalid: 'That time couldn’t be read.',
  range_required: 'The replay range was missing.',
  range_reversed: 'The replay range ends before it starts.',
  range_too_long: 'The replay range is too long.',
  busy: 'Home Assistant’s history is busy. Try again in a moment.',
  too_many: 'You’ve reached 5 Apple TVs.',
  not_paired: 'The app list isn’t paired.',
  needs_repair: 'This Apple TV needs pairing again.',
  in_use: 'Sources or rules still use this Apple TV.',
  bad_bundle_id: 'That app id isn’t valid.',
  unknown_app: 'No Apple TV has reported playing that app.',
  too_large: 'That file is over 1 MB. Use a smaller PNG or JPEG.',
  unsupported_type: 'Use a PNG or JPEG file.',
  bad_image: 'That image couldn’t be read.',
  bad_size: 'Use an image 64 to 2048 pixels on each side.',
  no_icon: 'That app has no icon yet.',
};

const errorOf = async (res: Response): Promise<ApiError> => {
  try {
    const body: unknown = await res.json();
    if (body && typeof body === 'object' && 'error' in body && typeof body.error === 'string') {
      const message = 'message' in body && typeof body.message === 'string' && body.message ? body.message : null;
      return new ApiError(res.status, message ?? ERROR_TEXT[body.error] ?? body.error, body.error);
    }
  } catch {
    // non-JSON body: fall through
  }
  return new ApiError(res.status, res.statusText || `HTTP ${res.status}`);
};

const errorText = async (res: Response): Promise<string> => (await errorOf(res)).message;

const readJson = async <T>(res: Response): Promise<T> => {
  if (!res.ok) throw await errorOf(res);
  return (await res.json()) as T;
};

export interface Api {
  getStatus(): Promise<Status>;
  getRulesSettings(): Promise<RulesSettingsResponse>;
  putRulesSettings(settingsVersion: number, settings: RulesSettings): Promise<RulesSettingsResponse>;
  /** With `at` (an ISO instant), a replay of the card as it looked then. */
  snapshot(sourceId: string, signal?: AbortSignal, at?: string): Promise<Snapshot>;
  /** The current picture of an image.* or camera.* entity, for choosing a card's crop. */
  pictureSnapshot(entityId: string, signal?: AbortSignal): Promise<Snapshot>;
  /** When a card's ha_state rules would have shown it in the last 30 days, newest first. */
  cardMoments(sourceId: string, signal?: AbortSignal): Promise<MomentsResponse>;
  /** Instants in [start, end] (at most 24 h) at which anything the card reads changed. */
  cardChanges(sourceId: string, start: string, end: string, signal?: AbortSignal): Promise<readonly string[]>;
  /** `domain` (e.g. "image") filters on the server, before the result cap. */
  haEntities(q: string, signal?: AbortSignal, domain?: string): Promise<HaEntity[]>;
  /** Without a source the director plays the first rule's source. */
  playNow(sourceId?: string): Promise<void>;
  /** Signs in to a CalDAV server and lists its calendars. Saves nothing. */
  checkCalDav(check: CalDavCheck): Promise<readonly PickedCalendar[]>;
  stop(): Promise<void>;
  skipToday(): Promise<void>;
  /** Clears the global skip and every suppression. */
  resume(): Promise<void>;
  /** "Restart now" = stop, then play-now. */
  restartNow(): Promise<void>;

  getReceiver(): Promise<ReceiverInfo>;
  discoverReceivers(): Promise<readonly FoundReceiver[]>;
  /** The receiver at one private IPv4 address, or null when nothing answered. */
  scanReceiver(ip: string): Promise<FoundReceiver | null>;
  /** Shows a PIN on the TV. With the session id, a new PIN for the same session. */
  pairStart(receiverId: string, clientName: string, sessionId?: string): Promise<string>;
  pairFinish(sessionId: string, pin: string): Promise<void>;
  pairCancel(): Promise<void>;
  receiverInterfaces(): Promise<NetworkInfo>;
  testReceiver(sessionId: string, bindIp: string): Promise<TestStarted>;
  commitReceiver(sessionId: string): Promise<ReceiverInfo>;
  abortReceiver(): Promise<void>;

  listAppleTvs(): Promise<AppleTvList>;
  discoverAppleTvs(): Promise<readonly FoundAppleTv[]>;
  /** The Apple TV at one private IPv4 address, or null when nothing answered. */
  scanAppleTv(ip: string): Promise<FoundAppleTv | null>;
  /** Shows a code on the Apple TV. With the session id: a new code, or Code 2 after Code 1. */
  atvPairStart(device: string, protocol: AtvProtocol, sessionId?: string): Promise<string>;
  atvPairFinish(sessionId: string, pin: string): Promise<AtvPairResult>;
  /** Save with AirPlay only (Code 2 skipped). */
  atvPairSkip(sessionId: string): Promise<AtvPairResult>;
  atvPairCancel(): Promise<void>;
  /** Throws AppleTvInUseError while sources or rules name it. */
  removeAppleTv(id: string): Promise<void>;
  appleTvApps(id: string): Promise<readonly AtvApp[]>;
  /** A configured HA media player's live state; rejects (404) until a saved source or rule names it. */
  haPlayer(entityId: string): Promise<HaPlayer>;
  refreshAppleTvApps(id: string): Promise<readonly AtvApp[]>;

  /** Up to 8 places matching `q` (at most 100 characters). Rejects with the server's message when the search is down. */
  geocode(q: string, signal?: AbortSignal): Promise<readonly GeocodePlace[]>;
  /** Home Assistant's home; null when it isn't connected or has none. */
  haHome(): Promise<HaHome | null>;
  /** The teams of a league the built-in scores cover, sorted by name. Rejects when the director can't get them. */
  sportsTeams(league: string, signal?: AbortSignal): Promise<readonly SportsTeam[]>;

  /** Every app an Apple TV has reported, and every app with an upload. */
  appIcons(): Promise<readonly AppIcon[]>;
  /** The file's bytes as they are; the director decides the type from them (PNG or JPEG). */
  uploadAppIcon(bundleId: string, file: Blob): Promise<AppIconChange>;
  /** Removes the upload; the App Store icon shows again, or none. */
  deleteAppIcon(bundleId: string): Promise<AppIconChange>;
}

export function createApi(transport: Fetch = (...args) => fetch(...args)): Api {
  const fetchFn: Fetch = async (...args) => {
    try {
      return await transport(...args);
    } catch (e) {
      throw isUnreachable(e) ? new Error(UNREACHABLE) : e;
    }
  };

  const command = async (path: string, body?: unknown): Promise<void> => {
    const init: RequestInit = body === undefined
      ? { method: 'POST' }
      : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
    const res = await fetchFn(path, init);
    if (!res.ok) throw await errorOf(res);
  };

  const postJson = async <T>(path: string, body: unknown): Promise<T> => readJson<T>(await fetchFn(path, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  }));

  const put = (settingsVersion: number, settings: RulesSettings) => fetchFn('/api/settings', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ settings_version: settingsVersion, settings }),
  });

  const fetchSnapshot = async (url: string, signal?: AbortSignal): Promise<Snapshot> => {
    const res = await fetchFn(url, { signal, cache: 'no-store' });
    if (!res.ok) {
      const reason = await errorText(res);
      throw new ApiError(res.status, res.status === 504 ? `Snapshot timed out. ${reason}` : reason);
    }
    const sourceWidth = Number(res.headers.get('X-Source-Width'));
    const sourceHeight = Number(res.headers.get('X-Source-Height'));
    if (!Number.isFinite(sourceWidth) || !Number.isFinite(sourceHeight) || sourceWidth <= 0 || sourceHeight <= 0) {
      throw new ApiError(res.status, 'snapshot missing source dimensions');
    }
    return { blob: await res.blob(), sourceWidth, sourceHeight };
  };

  return {
    getStatus: async () => readJson<Status>(await fetchFn('/api/status', { signal: AbortSignal.timeout(STATUS_TIMEOUT_MS) })),
    getRulesSettings: async () => readJson<RulesSettingsResponse>(await fetchFn('/api/settings')),

    async putRulesSettings(settingsVersion, settings) {
      const res = await put(settingsVersion, settings);
      if (res.status === 409) {
        const body = (await res.json()) as {
          error?: string; current?: RulesSettingsResponse; source_id?: string; rules?: string[];
        };
        if (body.error === 'source_in_use') throw new SourceInUseError(body.source_id ?? '', body.rules ?? []);
        if (body.current) throw new StaleSettingsError<RulesSettingsResponse>(body.current);
        throw new ApiError(409, body.error ?? 'conflict');
      }
      if (res.status === 422) {
        const body = (await res.json()) as { fields?: Record<string, string> };
        throw new InvalidSettingsError(body.fields ?? {});
      }
      return readJson<RulesSettingsResponse>(res);
    },

    snapshot: (sourceId, signal, at) =>
      fetchSnapshot(`/api/snapshot?source_id=${encodeURIComponent(sourceId)}${at ? `&at=${encodeURIComponent(at)}` : ''}`, signal),

    pictureSnapshot: (entityId, signal) => fetchSnapshot(`/api/ha/picture?entity_id=${encodeURIComponent(entityId)}`, signal),

    cardMoments: async (sourceId, signal) =>
      readJson<MomentsResponse>(await fetchFn(`/api/cards/${encodeURIComponent(sourceId)}/moments`, { signal, cache: 'no-store' })),

    cardChanges: async (sourceId, start, end, signal) =>
      readJson<readonly string[]>(await fetchFn(
        `/api/cards/${encodeURIComponent(sourceId)}/changes?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`,
        { signal, cache: 'no-store' })),

    haEntities: async (q, signal, domain) => {
      const filter = domain ? `&domain=${encodeURIComponent(domain)}` : '';
      return readJson<HaEntity[]>(await fetchFn(`/api/ha/entities?q=${encodeURIComponent(q)}${filter}`, { signal }));
    },

    async checkCalDav(check) {
      const res = await fetchFn('/api/calendar-sources/caldav/check', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(check),
      });
      if (res.status === 422) {
        const body = (await res.json()) as { fields?: Record<string, string> };
        throw new InvalidSettingsError(body.fields ?? {});
      }
      return (await readJson<{ calendars: PickedCalendar[] }>(res)).calendars;
    },
    playNow: (sourceId) => command('/play-now', sourceId === undefined ? undefined : { source_id: sourceId }),
    stop: () => command('/stop'),
    skipToday: () => command('/skip-today'),
    resume: () => command('/resume'),
    async restartNow() {
      await command('/stop');
      await command('/play-now');
    },

    getReceiver: async () => readJson<ReceiverInfo>(await fetchFn('/api/receiver', { cache: 'no-store' })),
    discoverReceivers: async () =>
      (await postJson<{ receivers: FoundReceiver[] }>('/api/receiver/discover', {})).receivers,
    async scanReceiver(ip) {
      try {
        return (await postJson<{ receiver: FoundReceiver }>('/api/receiver/scan', { ip })).receiver;
      } catch (e) {
        if (e instanceof ApiError && e.code === 'not_found') return null;
        throw e;
      }
    },
    pairStart: async (receiverId, clientName, sessionId) => (await postJson<{ session_id: string }>(
      '/api/receiver/pair/start',
      { receiver: receiverId, client_name: clientName, ...(sessionId ? { session_id: sessionId } : {}) },
    )).session_id,
    pairFinish: (sessionId, pin) => command('/api/receiver/pair/finish', { session_id: sessionId, pin }),
    pairCancel: () => command('/api/receiver/pair/cancel', {}),
    receiverInterfaces: async () => readJson<NetworkInfo>(await fetchFn('/api/receiver/interfaces', { cache: 'no-store' })),
    testReceiver: (sessionId, bindIp) => postJson<TestStarted>('/api/receiver/test', { session_id: sessionId, bind_ip: bindIp }),
    commitReceiver: (sessionId) => postJson<ReceiverInfo>('/api/receiver/commit', { session_id: sessionId }),
    abortReceiver: () => command('/api/receiver/abort', {}),

    listAppleTvs: async () => readJson<AppleTvList>(await fetchFn('/api/apple-tvs', { cache: 'no-store' })),
    discoverAppleTvs: async () =>
      (await postJson<{ apple_tvs: FoundAppleTv[] }>('/api/apple-tvs/discover', {})).apple_tvs,
    async scanAppleTv(ip) {
      try {
        return (await postJson<{ apple_tv: FoundAppleTv }>('/api/apple-tvs/scan', { ip })).apple_tv;
      } catch (e) {
        if (e instanceof ApiError && e.code === 'not_found') return null;
        throw e;
      }
    },
    atvPairStart: async (device, protocol, sessionId) => (await postJson<{ session_id: string }>(
      '/api/apple-tvs/pair/start', { device, protocol, ...(sessionId ? { session_id: sessionId } : {}) },
    )).session_id,
    atvPairFinish: (sessionId, pin) => postJson<AtvPairResult>('/api/apple-tvs/pair/finish', { session_id: sessionId, pin }),
    atvPairSkip: (sessionId) => postJson<AtvPairResult>('/api/apple-tvs/pair/skip', { session_id: sessionId }),
    atvPairCancel: () => command('/api/apple-tvs/pair/cancel', {}),
    async removeAppleTv(id) {
      const res = await fetchFn(`/api/apple-tvs/${encodeURIComponent(id)}`, { method: 'DELETE' });
      if (res.status === 409) {
        const body = (await res.clone().json().catch(() => ({}))) as { error?: string; sources?: string[]; rules?: string[] };
        if (body.error === 'in_use') throw new AppleTvInUseError(body.sources ?? [], body.rules ?? []);
      }
      if (!res.ok) throw await errorOf(res);
    },
    haPlayer: async (entityId) =>
      readJson<HaPlayer>(await fetchFn(`/api/ha-players/${encodeURIComponent(entityId)}`, { cache: 'no-store' })),
    appleTvApps: async (id) =>
      (await readJson<{ apps: AtvApp[] }>(await fetchFn(`/api/apple-tvs/${encodeURIComponent(id)}/apps`, { cache: 'no-store' }))).apps,
    refreshAppleTvApps: async (id) =>
      (await postJson<{ apps: AtvApp[] }>(`/api/apple-tvs/${encodeURIComponent(id)}/apps/refresh`, {})).apps,
    geocode: async (q, signal) =>
      (await readJson<{ results: GeocodePlace[] }>(await fetchFn(`/api/geocode?q=${encodeURIComponent(q)}`, { signal, cache: 'no-store' }))).results,
    sportsTeams: async (league, signal) =>
      readJson<SportsTeam[]>(await fetchFn('/api/sports/teams?league=' + encodeURIComponent(league), { signal, cache: 'no-store' })),
    haHome: async () => {
      const res = await fetchFn('/api/ha-home', { cache: 'no-store' });
      return res.status === 404 ? null : readJson<HaHome>(res);
    },
    appIcons: async () => (await readJson<{ apps: AppIcon[] }>(await fetchFn('/api/app-icons', { cache: 'no-store' }))).apps,
    uploadAppIcon: async (bundleId, file) => readJson<AppIconChange>(await fetchFn(appIconPath(bundleId), {
      method: 'PUT', headers: { 'Content-Type': file.type || 'application/octet-stream' }, body: file,
    })),
    deleteAppIcon: async (bundleId) => readJson<AppIconChange>(await fetchFn(appIconPath(bundleId), { method: 'DELETE' })),
  };
}
