// Time formatting in an explicit IANA zone (the location's), never the browser's.

const MINUTE_MS = 60_000;
const DAY_MS = 86_400_000;
const fix = (s: string) => s.replace(/ /g, ' ');

const dateParts = (date: Date, tz: string) => {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: tz, year: 'numeric', month: 'numeric', day: 'numeric',
    hour: 'numeric', minute: 'numeric', hourCycle: 'h23',
  }).formatToParts(date);
  const get = (type: string) => Number(parts.find((p) => p.type === type)?.value ?? 0);
  return { y: get('year'), m: get('month'), d: get('day'), h: get('hour') % 24, min: get('minute') };
};

export const fmtTime = (iso: string, tz: string): string =>
  fix(new Intl.DateTimeFormat('en-US', { timeZone: tz, hour: 'numeric', minute: '2-digit' }).format(new Date(iso)));

export const fmtDay = (iso: string, tz: string): string =>
  fix(new Intl.DateTimeFormat('en-US', { timeZone: tz, weekday: 'short', month: 'short', day: 'numeric' }).format(new Date(iso)));

/** Whole calendar days from `now` to `iso` in `tz` (0 today, 1 tomorrow, -1 yesterday). */
export function dayOffset(iso: string, now: Date, tz: string): number {
  const a = dateParts(new Date(iso), tz);
  const b = dateParts(now, tz);
  return Math.round((Date.UTC(a.y, a.m - 1, a.d) - Date.UTC(b.y, b.m - 1, b.d)) / DAY_MS);
}

export const minutesOfDay = (iso: string, tz: string): number => {
  const p = dateParts(new Date(iso), tz);
  return p.h * 60 + p.min;
};

/** "Today, 4:43 PM" for today, otherwise "Fri, Dec 4". */
export const fmtWhen = (iso: string, now: Date, tz: string): string =>
  dayOffset(iso, now, tz) === 0 ? `Today, ${fmtTime(iso, tz)}` : fmtDay(iso, tz);

/** "3:43 – 4:43 PM", dropping the first AM/PM when both match. */
export function fmtRange(startIso: string, endIso: string, tz: string): string {
  const a = fmtTime(startIso, tz);
  const b = fmtTime(endIso, tz);
  const [aClock, aPeriod] = a.split(' ');
  const [, bPeriod] = b.split(' ');
  return aPeriod === bPeriod ? `${aClock} – ${b}` : `${a} – ${b}`;
}

/** "tomorrow at 3:43 PM" / "today at 3:43 PM" / "Mon, Dec 7 at 3:43 PM". */
export function fmtAtDay(iso: string, now: Date, tz: string): string {
  const offset = dayOffset(iso, now, tz);
  const day = offset === 0 ? 'today' : offset === 1 ? 'tomorrow' : fmtDay(iso, tz);
  return `${day} at ${fmtTime(iso, tz)}`;
}

/** Plain-language distance from now, e.g. "about an hour from now". */
export function fmtFromNow(iso: string, now: Date): string {
  const minutes = Math.round((new Date(iso).getTime() - now.getTime()) / MINUTE_MS);
  if (minutes < 1) return 'any moment now';
  if (minutes < 60) return `${minutes} minute${minutes === 1 ? '' : 's'} from now`;
  const hours = Math.round(minutes / 60);
  return hours === 1 ? 'about an hour from now' : `about ${hours} hours from now`;
}

const pad = (n: number, width = 2) => String(n).padStart(width, '0');

/** "2026-12-05T18:52": the value a datetime-local input holds, for `date` on `tz`'s wall clock. */
export function toZonedLocal(date: Date, tz: string): string {
  const p = dateParts(date, tz);
  return [pad(p.y, 4), pad(p.m), pad(p.d)].join('-') + 'T' + [pad(p.h), pad(p.min)].join(':');
}

const wallClockMs = (date: Date, tz: string): number => {
  const p = dateParts(date, tz);
  return Date.UTC(p.y, p.m - 1, p.d, p.h, p.min);
};

/**
 * The instant a datetime-local value means on `tz`'s wall clock (not the browser's), or null when
 * it isn't a real local time there (malformed, or skipped by a clock change).
 */
export function fromZonedLocal(text: string, tz: string): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(text);
  if (!m) return null;
  const wall = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5]));
  const offsetAt = (instant: number) => wallClockMs(new Date(instant), tz) - Math.floor(instant / MINUTE_MS) * MINUTE_MS;
  let instant = wall - offsetAt(wall);
  instant = wall - offsetAt(instant);
  const result = new Date(instant);
  return Number.isNaN(result.getTime()) || toZonedLocal(result, tz) !== text ? null : result;
}

/** A release version reads "v0.2.0"; a main build's short sha stays bare. */
export const fmtVersion = (version: string): string => (/^\d+\.\d+\.\d+/.test(version) ? `v${version}` : version);
