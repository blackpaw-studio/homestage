import { describe, expect, it } from 'vitest';
import { MAX_CALENDARS, addCalendar, calendarsDraft, removeCalendar, toCalendarsPayload, validateCalendars } from './calendarsForm';

describe('the calendars draft', () => {
  it('starts from the saved list, empty when the server omits it', () => {
    expect(calendarsDraft({})).toEqual([]);
    expect(calendarsDraft({ calendars: ['calendar.family'] })).toEqual(['calendar.family']);
  });

  it('adds a calendar at the end without touching the list it was given', () => {
    const before = Object.freeze(['calendar.family']);
    expect(addCalendar(before, 'calendar.work')).toEqual(['calendar.family', 'calendar.work']);
    expect(before).toEqual(['calendar.family']);
  });

  it('does not list a calendar twice', () => {
    expect(addCalendar(['calendar.family'], 'calendar.family')).toEqual(['calendar.family']);
  });

  it('removes by position', () => {
    expect(removeCalendar(['calendar.a', 'calendar.b', 'calendar.c'], 1)).toEqual(['calendar.a', 'calendar.c']);
  });
});

describe('validateCalendars', () => {
  it('accepts none, one and the most', () => {
    expect(validateCalendars([])).toEqual({});
    expect(validateCalendars(['calendar.family'])).toEqual({});
    expect(validateCalendars(Array.from({ length: MAX_CALENDARS }, (_, i) => `calendar.c${i}`))).toEqual({});
  });

  it('refuses one more than the most', () => {
    const list = Array.from({ length: MAX_CALENDARS + 1 }, (_, i) => `calendar.c${i}`);
    expect(validateCalendars(list)).toEqual({ calendars: `Up to ${MAX_CALENDARS} calendars.` });
  });

  it('names a row that is not a calendar entity, keyed as the server keys it', () => {
    expect(validateCalendars(['calendar.family', 'sensor.x', ''])).toEqual({
      'calendars.1': 'Pick a calendar.', 'calendars.2': 'Pick a calendar.',
    });
  });

  it('names a repeated row', () => {
    expect(validateCalendars(['calendar.a', 'calendar.a'])).toEqual({ 'calendars.1': 'That calendar is already listed.' });
  });
});

describe('toCalendarsPayload', () => {
  it('sends the list trimmed, so clearing it sends an empty list the server takes as "none"', () => {
    expect(toCalendarsPayload([' calendar.family '])).toEqual(['calendar.family']);
    expect(toCalendarsPayload([])).toEqual([]);
  });
});
