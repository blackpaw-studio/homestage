// Settings › Location form logic: the draft (coordinates as the text being typed), validation mirrored from
// director/config.py's LocationConfig, what a place search or Home Assistant fills in, and the PUT payload.
import type { GeocodePlace, HaHome, Location, LocationSource, RulesInfo } from './api';
import type { FieldErrors } from './formRules';

export const MAX_QUERY_LENGTH = 100;

export interface LocationDraft {
  readonly lat: string;
  readonly lon: string;
  readonly tz: string;
  /** Reset to config was pressed and nothing has been typed since: saving clears the override. */
  readonly reset: boolean;
  /** Home Assistant gave a position but no zone: the user has to choose one. */
  readonly zoneNeeded: boolean;
}

type LocationInfo = Pick<RulesInfo, 'location' | 'location_source' | 'location_default'>;

const fromLocation = (l: Location): Pick<LocationDraft, 'lat' | 'lon' | 'tz'> => ({ lat: String(l.lat), lon: String(l.lon), tz: l.tz });

export const locationDraft = (info: LocationInfo): LocationDraft =>
  ({ ...fromLocation(info.location), reset: false, zoneNeeded: false });

/** A coordinate to four places with a true minus; text that isn't a number yet (mid-typing) is shown as typed. */
export const formatCoord = (value: number | string): string => {
  const n = typeof value === 'number' ? value : numberOf(value);
  return Number.isFinite(n) ? n.toFixed(4).replace('-', '−') : String(value);
};

/** The message ended as a sentence: a period is added only when it doesn't already end in punctuation. */
export const endSentence = (message: string): string => {
  const text = message.trimEnd();
  return /[.!?…]$/.test(text) ? text : `${text}.`;
};

export const locationSourceLabel = (source: LocationSource): string => (source === 'config' ? 'from config' : 'set here');

export const pickPlace = (draft: LocationDraft, place: GeocodePlace): LocationDraft =>
  ({ ...draft, ...fromLocation(place), reset: false, zoneNeeded: false });

export const applyHaHome = (draft: LocationDraft, home: HaHome): LocationDraft =>
  ({ ...draft, lat: String(home.lat), lon: String(home.lon), tz: home.tz ?? '', reset: false, zoneNeeded: home.tz === null });

export const resetLocation = (info: LocationInfo): LocationDraft =>
  ({ ...fromLocation(info.location_default), reset: true, zoneNeeded: false });

export const editLocation = (draft: LocationDraft, edit: Partial<Pick<LocationDraft, 'lat' | 'lon' | 'tz'>>): LocationDraft =>
  ({ ...draft, ...edit, reset: false });

/** A finite number from what was typed, else NaN (an empty field is not zero). */
const numberOf = (text: string): number => (text.trim() === '' ? Number.NaN : Number(text));

const inRange = (n: number, limit: number): boolean => Number.isFinite(n) && n >= -limit && n <= limit;

export function validateLocation(draft: LocationDraft): FieldErrors {
  if (draft.reset) return {};
  const out: Record<string, string> = {};
  if (!inRange(numberOf(draft.lat), 90)) out['location.lat'] = 'Latitude is a number from −90 to 90.';
  if (!inRange(numberOf(draft.lon), 180)) out['location.lon'] = 'Longitude is a number from −180 to 180.';
  if (draft.tz.trim() === '') out['location.tz'] = draft.zoneNeeded ? 'Home Assistant has no time zone: choose one.' : 'Choose a time zone.';
  return out;
}

const same = (a: LocationDraft, b: LocationDraft): boolean =>
  a.lat === b.lat && a.lon === b.lon && a.tz === b.tz && a.reset === b.reset;

export const locationChanged = (draft: LocationDraft, original: LocationDraft): boolean => !same(draft, original);

/** What to put in the settings' `location`: undefined leaves it as saved, null clears the override. */
export function toLocationPayload(draft: LocationDraft, original: LocationDraft): Location | null | undefined {
  if (!locationChanged(draft, original)) return undefined;
  if (draft.reset) return null;
  return { lat: numberOf(draft.lat), lon: numberOf(draft.lon), tz: draft.tz.trim() };
}
