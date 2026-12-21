// Settings › Calendars: the calendar entities the agenda and the next-up chip read. Pure edits on the list and the
// checks that mirror director/settings.py (`_check_calendars`).
import type { RulesSettings } from './api';
import { MAX_CALENDARS } from './activitiesForm';
import type { FieldErrors } from './formRules';

export { MAX_CALENDARS };

const CALENDAR_ENTITY = /^calendar\.[a-z0-9_]+$/;

/** The saved list; the server leaves the key out while it is empty. */
export const calendarsDraft = (settings: Pick<RulesSettings, 'calendars'>): readonly string[] => settings.calendars ?? [];

export const addCalendar = (list: readonly string[], entityId: string): readonly string[] =>
  list.includes(entityId) ? list : [...list, entityId];

export const removeCalendar = (list: readonly string[], index: number): readonly string[] => list.filter((_, i) => i !== index);

/** Keys are the server's: `calendars` for the list, `calendars.<i>` for a row. Empty means valid. */
export function validateCalendars(list: readonly string[]): FieldErrors {
  const out: Record<string, string> = {};
  if (list.length > MAX_CALENDARS) out.calendars = `Up to ${MAX_CALENDARS} calendars.`;
  list.forEach((id, i) => {
    if (!CALENDAR_ENTITY.test(id.trim())) out[`calendars.${i}`] = 'Pick a calendar.';
    else if (list.findIndex((other) => other.trim() === id.trim()) !== i) out[`calendars.${i}`] = 'That calendar is already listed.';
  });
  return out;
}

export const toCalendarsPayload = (list: readonly string[]): readonly string[] => list.map((id) => id.trim());
