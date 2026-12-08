// Day-track geometry for the rule editor. Minutes are minutes after local
// midnight; a rail may run past 1440 into the next day.
import { minutesOfDay } from './format';

const DAY = 1440;
const HOUR = 60;
const SUN_PAD = HOUR;
const SUN_MIN_SPAN = 5 * HOUR;

export interface Rail {
  readonly start: number;
  readonly span: number;
  readonly labels: readonly string[];
}

/** The night rail used for schedules and active hours: 12 PM to 12 PM the next day. */
export const NIGHT: Rail = { start: 720, span: DAY, labels: ['12 PM', '6 PM', '12 AM', '6 AM', '12 PM'] };

const minutesOf = (hhmm: string): number => {
  const [h = 0, m = 0] = hhmm.split(':').map(Number);
  return h * HOUR + m;
};

const hourLabel = (minutes: number): string => {
  const h = Math.floor((((minutes % DAY) + DAY) % DAY) / HOUR);
  return `${h % 12 === 0 ? 12 : h % 12} ${h < 12 ? 'AM' : 'PM'}`;
};

/** Where an HH:MM window sits on the night rail; one that crosses noon splits at the rail's ends. */
export function nightWindows(start: string, end: string): Array<[number, number]> {
  const railEnd = NIGHT.start + NIGHT.span;
  const a = minutesOf(start) < NIGHT.start ? minutesOf(start) + DAY : minutesOf(start);
  const b = minutesOf(end) <= NIGHT.start ? minutesOf(end) + DAY : minutesOf(end);
  return b > a ? [[a, b]] : [[a, railEnd], [NIGHT.start, b]];
}

/** A rail one hour either side of a sun window, on whole hours, never narrower than five hours. */
export function sunTrack(startIso: string, endIso: string, tz: string): Rail {
  const a = minutesOfDay(startIso, tz);
  const rawB = minutesOfDay(endIso, tz);
  const b = rawB < a ? rawB + DAY : rawB;
  const start = Math.floor((a - SUN_PAD) / HOUR) * HOUR;
  const span = Math.max(Math.ceil((b + SUN_PAD) / HOUR) * HOUR - start, SUN_MIN_SPAN);
  const labels = Array.from({ length: span / HOUR + 1 }, (_, i) => hourLabel(start + i * HOUR));
  return { start, span, labels };
}

/** An instant's minute on a rail, moved a day forward when the rail runs past midnight. */
export function onRail(iso: string, tz: string, rail: Rail): number {
  const m = minutesOfDay(iso, tz);
  return m < rail.start ? m + DAY : m;
}
