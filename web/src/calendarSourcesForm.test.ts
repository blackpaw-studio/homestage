import { describe, expect, it } from 'vitest';
import type { CalendarSource } from './api';
import {
  addSource, calendarCount, canCheck, checkRequest, editAccount, newAccount, newLink, passwordRequired, pickFound,
  removeSource, sourceErrorText, toSourcesPayload, toggleCalendar, validateSources,
} from './calendarSourcesForm';

const LINK: CalendarSource = { id: 'family', kind: 'ics', name: 'Family', host: 'calendar.google.com', url_set: true };
const HOME = { id: 'ab12', url: 'https://p42-caldav.icloud.com/1/home/', name: 'Home', color: '#ff0000' };
const ACCOUNT: CalendarSource = {
  id: 'icloud', kind: 'caldav', name: 'iCloud', server: 'https://caldav.icloud.com', username: 'sam@example.com',
  password_set: true, calendars: [HOME],
};
const typed = (over: object) => ({ ...newAccount('https://caldav.fastmail.com'), username: 'sam', password: 'app-pw', calendars: [HOME], ...over });

describe('toSourcesPayload', () => {
  it('sends nothing when nothing changed, so the saved list is kept', () => {
    expect(toSourcesPayload([LINK, ACCOUNT], [LINK, ACCOUNT])).toBeUndefined();
  });

  it('never invents a secret or echoes a display field for a saved source', () => {
    expect(toSourcesPayload([{ ...LINK, name: 'Fam' }, ACCOUNT], [LINK, ACCOUNT])).toEqual([
      { id: 'family', kind: 'ics', name: 'Fam' },
      { id: 'icloud', kind: 'caldav', name: 'iCloud', server: ACCOUNT.server, username: 'sam@example.com', calendars: [HOME] },
    ]);
  });

  it('sends a secret only when one was typed, and no id for a new source', () => {
    const link = { ...newLink(), name: ' Work ', url: ' webcal://example.com/a.ics ' };
    expect(toSourcesPayload([link, { ...ACCOUNT, password: '' }, typed({})], [])).toEqual([
      { kind: 'ics', name: 'Work', url: 'webcal://example.com/a.ics' },
      { id: 'icloud', kind: 'caldav', name: 'iCloud', server: ACCOUNT.server, username: 'sam@example.com', calendars: [HOME] },
      { kind: 'caldav', name: '', server: 'https://caldav.fastmail.com', username: 'sam', password: 'app-pw', calendars: [HOME] },
    ]);
  });

  it('sends an empty list to clear the last one', () => {
    expect(toSourcesPayload([], [LINK])).toEqual([]);
  });
});

describe('passwords', () => {
  it('is demanded again when the server or username of a saved account changes', () => {
    expect(passwordRequired(ACCOUNT, [ACCOUNT])).toBe(false);
    for (const patch of [{ server: 'https://dav.example.com' }, { username: 'alex' }]) {
      const moved = { ...editAccount(ACCOUNT, patch, [ACCOUNT]), calendars: [HOME] };
      expect(passwordRequired(moved, [ACCOUNT])).toBe(true);
      expect(validateSources([moved], [ACCOUNT], 0)['calendar_sources.0.password']).toMatch(/server or username changed/);
    }
  });

  it('drops the picked calendars with the server, and brings them back with it', () => {
    const moved = editAccount(ACCOUNT, { server: 'https://dav.example.com' }, [ACCOUNT]);
    expect(moved.calendars).toEqual([]);
    expect(editAccount(moved, { server: ACCOUNT.server }, [ACCOUNT]).calendars).toEqual([HOME]);
  });

  it('checks with the stored password only for the saved server and username', () => {
    expect(checkRequest(ACCOUNT, [ACCOUNT])).toEqual({ server: ACCOUNT.server, username: 'sam@example.com', source_id: 'icloud' });
    const moved = { ...editAccount(ACCOUNT, { username: 'alex' }, [ACCOUNT]), password: 'new' };
    expect(checkRequest(moved, [ACCOUNT])).toEqual({ server: ACCOUNT.server, username: 'alex', password: 'new' });
    expect(canCheck(ACCOUNT, [ACCOUNT])).toBe(true);
    expect(canCheck({ ...moved, password: '' }, [ACCOUNT])).toBe(false);
    expect(canCheck(newAccount('https://caldav.icloud.com'), [])).toBe(false);
  });
});

describe('validateSources', () => {
  it('counts Home Assistant, links and ticked calendars against one limit of 10', () => {
    const many = { ...typed({}), calendars: [HOME, { ...HOME, url: 'https://x/2' }] };
    expect(calendarCount(7, [LINK, many])).toBe(10);
    expect(validateSources([LINK, many], [LINK], 7)).toEqual({});
    expect(validateSources([LINK, many], [LINK], 8)).toEqual({ calendar_sources: 'Up to 10 calendars.' });
  });

  it('names what a new source is missing, keyed as the server keys it', () => {
    expect(validateSources([newLink(), newAccount('')], [], 0)).toEqual({
      'calendar_sources.0.url': 'Paste the calendar link.',
      'calendar_sources.1.server': 'Enter the server’s https:// address.',
      'calendar_sources.1.username': 'Enter the username.',
      'calendar_sources.1.password': 'Enter the password.',
      'calendar_sources.1.calendars': 'Check the account, then tick at least one calendar.',
    });
  });

  it('refuses a link or server that isn’t one', () => {
    const errors = validateSources([{ ...newLink(), url: 'calendar.google.com' }, typed({ server: 'http://nas.lan' })], [], 0);
    expect(errors['calendar_sources.0.url']).toBeDefined();
    expect(errors['calendar_sources.1.server']).toBeDefined();
  });

  it('wants a saved link’s replacement filled in, or the replace cancelled', () => {
    expect(validateSources([{ ...LINK, url: '' }], [LINK], 0)).toEqual({ 'calendar_sources.0.url': 'Paste the calendar link.' });
  });
});

describe('the list', () => {
  it('adds and removes without touching the input', () => {
    const before = Object.freeze([LINK]);
    expect(addSource(before, ACCOUNT)).toEqual([LINK, ACCOUNT]);
    expect(removeSource([LINK, ACCOUNT], 0)).toEqual([ACCOUNT]);
    expect(before).toEqual([LINK]);
  });

  it('keeps only the picks the server still offers after a check, with its names', () => {
    const found = [{ url: HOME.url, name: 'House', color: null }, { url: 'https://x/work', name: 'Work', color: null }];
    const gone = { ...HOME, url: 'https://x/gone' };
    expect(pickFound([HOME, gone], found)).toEqual([{ id: 'ab12', url: HOME.url, name: 'House', color: null }]);
  });

  it('ticks and unticks a calendar by its address', () => {
    const work = { url: 'https://x/work', name: 'Work', color: null };
    expect(toggleCalendar([HOME], work)).toEqual([HOME, work]);
    expect(toggleCalendar([HOME, work], HOME)).toEqual([work]);
  });
});

describe('sourceErrorText', () => {
  it('words an account-wide failure once, and lists differing ones by calendar', () => {
    const two = { ...ACCOUNT, calendars: [HOME, { ...HOME, id: 'cd34', name: 'Work' }] };
    expect(sourceErrorText(two, { 'icloud/ab12': 'auth failed', 'icloud/cd34': 'auth failed' }))
      .toEqual({ account: 'Sign-in failed: check the password', calendars: {} });
    expect(sourceErrorText(two, { 'icloud/cd34': 'not found' })).toEqual({ account: null, calendars: { cd34: 'Calendar not found' } });
    expect(sourceErrorText(LINK, { family: 'not a calendar' })).toEqual({ account: 'That link isn’t a calendar', calendars: {} });
  });
});
