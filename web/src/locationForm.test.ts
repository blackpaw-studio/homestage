import { describe, expect, it } from 'vitest';
import type { GeocodePlace, HaHome, Location, LocationSource } from './api';
import {
  applyHaHome, editLocation, locationChanged, locationDraft, locationSourceLabel, pickPlace, resetLocation,
  toLocationPayload, validateLocation, endSentence, formatCoord,
} from './locationForm';

const CONFIG: Location = { lat: 41, lon: -122.4, tz: 'America/Los_Angeles' };
const MOVED: Location = { lat: 41.2, lon: -122.6, tz: 'America/Denver' };
const info = (location: Location, source: LocationSource) => ({ location, location_source: source, location_default: CONFIG });
const PLACE: GeocodePlace = { name: 'Springfield', admin: 'Exampleland', country: 'Testia', lat: 41.5, lon: -121.9, tz: 'America/Chicago' };

describe('locationDraft', () => {
  it('reads the effective location as editable text', () => {
    const draft = locationDraft(info(MOVED, 'settings'));
    expect(draft).toMatchObject({ lat: '41.2', lon: '-122.6', tz: 'America/Denver', reset: false, zoneNeeded: false });
  });

  it('says where the location comes from', () => {
    expect(locationSourceLabel('config')).toBe('from config');
    expect(locationSourceLabel('settings')).toBe('set here');
  });
});

describe('pickPlace', () => {
  it('fills the latitude, longitude and time zone from the chosen place', () => {
    const draft = pickPlace(locationDraft(info(CONFIG, 'config')), PLACE);
    expect(draft).toMatchObject({ lat: '41.5', lon: '-121.9', tz: 'America/Chicago', reset: false, zoneNeeded: false });
  });
});

describe('applyHaHome', () => {
  const home = (tz: string | null): HaHome => ({ lat: 41.1, lon: -122.3, tz });

  it('fills all three fields when Home Assistant knows its zone', () => {
    expect(applyHaHome(locationDraft(info(CONFIG, 'config')), home('America/Denver')))
      .toMatchObject({ lat: '41.1', lon: '-122.3', tz: 'America/Denver', zoneNeeded: false });
  });

  it('asks for a zone when Home Assistant has none, and refuses to save until one is chosen', () => {
    const draft = applyHaHome(locationDraft(info(CONFIG, 'config')), home(null));
    expect(draft).toMatchObject({ lat: '41.1', lon: '-122.3', tz: '', zoneNeeded: true });
    expect(validateLocation(draft)['location.tz']).toMatch(/time zone/i);
    expect(validateLocation(editLocation(draft, { tz: 'America/Denver' }))).toEqual({});
  });
});

describe('validateLocation', () => {
  const draft = locationDraft(info(CONFIG, 'config'));

  it('accepts a good location', () => {
    expect(validateLocation(draft)).toEqual({});
  });

  it.each([
    ['lat', '91', 'location.lat'], ['lat', '-90.5', 'location.lat'], ['lat', '', 'location.lat'], ['lat', 'abc', 'location.lat'],
    ['lon', '181', 'location.lon'], ['lon', '-180.1', 'location.lon'], ['lon', '', 'location.lon'], ['lon', 'NaN', 'location.lon'],
    ['tz', '', 'location.tz'], ['tz', '   ', 'location.tz'],
  ] as const)('rejects %s = %j', (field, value, path) => {
    expect(Object.keys(validateLocation(editLocation(draft, { [field]: value })))).toEqual([path]);
  });

  it('accepts the edges of the range', () => {
    expect(validateLocation(editLocation(draft, { lat: '-90', lon: '180' }))).toEqual({});
  });

  it('does not check a location that is being reset to the config', () => {
    expect(validateLocation(resetLocation(info(MOVED, 'settings')))).toEqual({});
  });
});

describe('toLocationPayload', () => {
  const original = locationDraft(info(CONFIG, 'config'));

  it('omits the field when nothing changed', () => {
    expect(toLocationPayload(original, original)).toBeUndefined();
    expect(locationChanged(original, original)).toBe(false);
  });

  it('sends the new location as numbers', () => {
    const draft = pickPlace(original, PLACE);
    expect(toLocationPayload(draft, original)).toEqual({ lat: 41.5, lon: -121.9, tz: 'America/Chicago' });
    expect(locationChanged(draft, original)).toBe(true);
  });

  it('trims the zone', () => {
    expect(toLocationPayload(editLocation(original, { tz: ' America/Denver ' }), original)).toMatchObject({ tz: 'America/Denver' });
  });

  it('sends null to clear a saved override: Reset to config', () => {
    const saved = locationDraft(info(MOVED, 'settings'));
    const reset = resetLocation(info(MOVED, 'settings'));
    expect(reset).toMatchObject({ lat: '41', lon: '-122.4', tz: 'America/Los_Angeles', reset: true });
    expect(toLocationPayload(reset, saved)).toBeNull();
  });

  it('editing after a reset makes it a new override again', () => {
    const saved = locationDraft(info(MOVED, 'settings'));
    const edited = editLocation(resetLocation(info(MOVED, 'settings')), { lat: '40' });
    expect(edited.reset).toBe(false);
    expect(toLocationPayload(edited, saved)).toEqual({ lat: 40, lon: -122.4, tz: 'America/Los_Angeles' });
  });
});

describe('endSentence', () => {
  it('adds a period to a message with no closing punctuation', () => {
    expect(endSentence('couldn’t reach the search service')).toBe('couldn’t reach the search service.');
  });
  it.each(['Try later.', 'Really?', 'No!'])('leaves %s as it is', (m) => expect(endSentence(m)).toBe(m));
});

describe('formatCoord', () => {
  it('uses four places and a true minus', () => expect(formatCoord(-122.4)).toBe('−122.4000'));
  it('formats a typed number the same way', () => expect(formatCoord('41.004081')).toBe('41.0041'));
  it('shows unfinished text as typed', () => expect(formatCoord('4x')).toBe('4x'));
});
