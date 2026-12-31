import { describe, expect, it } from 'vitest';
import type { BriefingCard } from './api';
import {
  MAX_BRIEFING_ITEMS, addItem, briefingErrors, briefingPayload, emptyBriefing, pickItem, removeItem, setItemLabel, unitForLocale,
} from './briefingForm';
import { deepFreeze } from './galleryBase';

const item = (entity_id: string, label: string | null = null) => ({ entity_id, label });
const briefing = (...items: BriefingCard['items']): BriefingCard => deepFreeze({ temperature_unit: 'celsius', items });
const pick = (entity_id: string, name: string) => ({ entity_id, name, state: '' });

describe('unitForLocale', () => {
  it.each([['en-US', 'fahrenheit'], ['en-GB', 'celsius'], ['de', 'celsius'], ['en', 'fahrenheit'], ['es-PR', 'fahrenheit']])(
    'reads %s as %s', (locale, unit) => expect(unitForLocale(locale)).toBe(unit));

  it('falls back to Celsius for a locale it can’t read', () => {
    expect(unitForLocale('')).toBe('celsius');
  });
});

describe('items', () => {
  it('adds rows up to the limit', () => {
    let card = emptyBriefing('fahrenheit');
    for (let i = 0; i <= MAX_BRIEFING_ITEMS; i += 1) card = addItem(card);
    expect(card.items).toHaveLength(3);
  });

  it('removes one row and keeps the rest', () => {
    expect(removeItem(briefing(item('sensor.a'), item('sensor.b')), 0).items).toEqual([item('sensor.b')]);
  });

  it('labels a picked entity with its name, clipped to 30 characters', () => {
    const out = pickItem(briefing(item('')), 0, pick('sensor.packages', 'Packages waiting at the front door today'));
    expect(out.items).toEqual([item('sensor.packages', 'Packages waiting at the front')]);
  });

  it('leaves an ID typed by hand unlabeled', () => {
    expect(pickItem(briefing(item('')), 0, pick('sensor.packages', 'sensor.packages')).items).toEqual([item('sensor.packages')]);
  });

  it('keeps the typed label when the same entity is picked again', () => {
    const card = briefing(item('sensor.packages', 'Mail'));
    expect(pickItem(card, 0, pick('sensor.packages', 'Packages')).items).toEqual(card.items);
  });

  it('holds a cleared label as null', () => {
    expect(setItemLabel(briefing(item('sensor.a', 'A')), 0, '').items).toEqual([item('sensor.a')]);
  });
});

describe('briefingPayload', () => {
  it('trims, sends a blank label as null and drops empty rows', () => {
    expect(briefingPayload(briefing(item(' sensor.a ', '  Mail '), item('sensor.b', '   '), item(''))).items)
      .toEqual([item('sensor.a', 'Mail'), item('sensor.b')]);
  });
});

describe('briefingErrors', () => {
  it('accepts unlabeled items and empty rows', () => {
    expect(briefingErrors(briefing(item('sensor.a'), item('')))).toEqual({});
  });

  it('reports a missing, invalid or repeated entity and a long label on the server’s paths', () => {
    expect(Object.keys(briefingErrors(briefing(item('', 'Mail'), item('not an id'))))).toEqual(
      ['card.briefing.items.0.entity_id', 'card.briefing.items.1.entity_id']);
    expect(Object.keys(briefingErrors(briefing(item('sensor.a'), item('sensor.a'))))).toEqual(['card.briefing.items.1.entity_id']);
    expect(Object.keys(briefingErrors(briefing(item('sensor.a', 'x'.repeat(31)))))).toEqual(['card.briefing.items.0.label']);
  });

  it('numbers errors by the row on screen, not the row sent', () => {
    expect(Object.keys(briefingErrors(briefing(item(''), item('nope'))))).toEqual(['card.briefing.items.1.entity_id']);
  });
});
