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

const NATIVE_PROBLEMS: Readonly<Record<string, string>> = {
  'auth failed': 'Sign-in failed: check the password',
  'not found': 'Calendar not found',
  unreachable: 'Couldn’t reach the server',
  'timed out': 'The server took too long to answer',
  'too large': 'The calendar is too large',
  'not a calendar': 'That address isn’t a calendar',
  'address not allowed': 'That address isn’t allowed',
  'redirected to another server': 'Redirected to another server',
};
const LINK_PROBLEMS: Readonly<Record<string, string>> = {
  ...NATIVE_PROBLEMS, 'auth failed': 'The link was refused: paste a fresh one', 'not found': 'The link wasn’t found',
  'not a calendar': 'That link isn’t a calendar',
};

/** The reason a link or CalDAV calendar couldn't be loaded: the director's fixed vocabulary. */
export const nativeCalendarProblem = (reason: string, kind: 'ics' | 'caldav'): string =>
  (kind === 'ics' ? LINK_PROBLEMS : NATIVE_PROBLEMS)[reason] ?? `Couldn’t load: ${reason}`;

/** The director's reason a calendar couldn't be loaded, as Settings words it. */
export const calendarProblem = (reason: string): string => CALENDAR_PROBLEMS[reason] ?? `Couldn’t load: ${reason}`;
