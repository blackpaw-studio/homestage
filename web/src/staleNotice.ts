// Wording for data the director couldn't bring up to date.
import { UNREACHABLE } from './api';
import { dayOffset, fmtDay, fmtTime } from './format';

export function staleNotice(error: string | null, since: string, now: Date, tz: string): { title: string; body: string } {
  const at = dayOffset(since, now, tz) === 0 ? fmtTime(since, tz) : `${fmtDay(since, tz)}, ${fmtTime(since, tz)}`;
  const age = `What you see is from ${at} and may be out of date.`;
  return error === null || error === UNREACHABLE
    ? { title: 'Can’t reach the director', body: age }
    : { title: 'Status isn’t updating', body: `${error.replace(/\.$/, '')}. ${age}` };
}

const CALENDAR_PROBLEMS: Readonly<Record<string, string>> = {
  'not found': 'Not found in Home Assistant',
  unavailable: 'Unavailable in Home Assistant',
  'no events returned': 'Home Assistant returned nothing for it',
};

/** The director's reason a calendar couldn't be loaded, as Settings words it. */
export const calendarProblem = (reason: string): string => CALENDAR_PROBLEMS[reason] ?? `Couldn’t load: ${reason}`;
