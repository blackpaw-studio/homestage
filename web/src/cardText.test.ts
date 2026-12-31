import { describe, expect, it } from 'vitest';
import type { Card, EventCard } from './api';
import { cardSourceFoot, fieldShows, fmtInstant, humanizeCode, momentLabel, previewReadout } from './cardText';

const TZ = 'America/New_York';
const NOW = new Date('2026-12-07T00:30:00Z'); // 7:30 PM in New York
const ent = (state: string, entity_id = 'sensor.eta') => ({ entity_id, name: 'ETA', state });

describe('fmtInstant', () => {
  it('reads like the card: clock time · relative, as the renderer words it', () => {
    expect(fmtInstant(new Date('2026-12-07T00:42:00Z'), NOW, TZ)).toBe('7:42 PM · in 12 min');
    expect(fmtInstant(new Date('2026-12-07T00:27:00Z'), NOW, TZ)).toBe('7:27 PM · 3 min ago');
    expect(fmtInstant(new Date('2026-12-07T00:30:30Z'), NOW, TZ)).toBe('7:30 PM · now');
    expect(fmtInstant(new Date('2026-12-07T02:05:00Z'), NOW, TZ)).toBe('9:05 PM · in 1 h 35 min');
  });
});

describe('fieldShows', () => {
  it('asks for an entity until one is picked', () => {
    expect(fieldShows(null, '', null, NOW, TZ)).toEqual({ kind: 'empty' });
  });

  it('shows the state, and formats an ISO instant with an offset as a time', () => {
    expect(fieldShows(ent('On the way'), 'sensor.eta', null, NOW, TZ)).toEqual({ kind: 'value', text: 'On the way' });
    expect(fieldShows(ent('2026-12-07T00:42:00+00:00'), 'sensor.eta', null, NOW, TZ))
      .toEqual({ kind: 'value', text: '7:42 PM · in 12 min', note: 'timestamp' });
  });

  it('says the field is hidden while the state is unknown, unavailable or empty', () => {
    for (const state of ['unknown', 'unavailable', '']) {
      expect(fieldShows(ent(state), 'sensor.eta', null, NOW, TZ)).toEqual({ kind: 'hidden', state: state || 'empty' });
    }
  });

  it('names the attribute it reads (values stay on the director)', () => {
    expect(fieldShows(ent('not_home'), 'device_tracker.c', 'courier_name', NOW, TZ)).toEqual({ kind: 'attribute', name: 'courier_name' });
  });

  it('waits for Home Assistant on an entity it hasn’t looked up', () => {
    expect(fieldShows(null, 'sensor.typed_by_hand', null, NOW, TZ)).toEqual({ kind: 'pending' });
  });
});

describe('previewReadout', () => {
  const card: Card = {
    title: 'Dinner',
    fields: [{ label: 'Status', entity_id: 's.a', attribute: null }, { label: 'ETA', entity_id: 's.b', attribute: null },
      { label: 'PIN', entity_id: 's.c', attribute: null }],
    highlight_field: 2,
    image_entity: null,
    map: { tracker_entity: 'device_tracker.c' },
  };

  it('says when it was drawn and what the layout holds', () => {
    expect(previewReadout(card, { at: NOW, tz: TZ, mapKeyMissing: false }))
      .toBe('Live from Home Assistant at 7:30 PM. Follows device_tracker.c on the map, PIN large, 2 more fields.');
  });

  it('says a map needs a key when the tiles have none', () => {
    expect(previewReadout(card, { at: NOW, tz: TZ, mapKeyMissing: true })).toContain('Add a map key in Settings to show maps.');
  });

  it('describes a progress card by what it shows, not by its field count', () => {
    const progress: Card = { ...card, highlight_field: null, map: null, layout: 'progress',
      fields: [...card.fields, { label: 'Started', entity_id: 's.d', attribute: null }],
      progress: { end: 1, start: 3, percent: null, details: [0, 2] } };
    expect(previewReadout(progress, { at: NOW, tz: TZ, mapKeyMissing: false }))
      .toBe('Live from Home Assistant at 7:30 PM. Counts down to ETA with a bar, 2 details.');
    expect(previewReadout({ ...progress, progress: { end: 1, start: null, percent: null, details: [0] } }, { at: NOW, tz: TZ, mapKeyMissing: false }))
      .toBe('Live from Home Assistant at 7:30 PM. Counts down to ETA, 1 detail.');
    expect(previewReadout({ ...progress, progress: { end: null, start: null, percent: null, details: [] } }, { at: NOW, tz: TZ, mapKeyMissing: false }))
      .toBe('Live from Home Assistant at 7:30 PM. Pick the end field.');
  });

  it('handles a card with no extras', () => {
    expect(previewReadout({ ...card, fields: [card.fields[0]!], highlight_field: null, map: null }, { at: NOW, tz: TZ, mapKeyMissing: true }))
      .toBe('Live from Home Assistant at 7:30 PM. 1 field.');
  });
});

describe('momentLabel', () => {
  const moment = { rule_id: 'r', rule_name: 'Dashbird delivery', start: '2026-12-05T23:41:00Z', end: '2026-12-06T00:28:00Z' };

  it('names the day, the span and the rule', () => {
    expect(momentLabel(moment, TZ)).toBe('Sat Dec 5 · 6:41 – 7:28 PM · Dashbird delivery');
  });

  it('reads an in-progress moment as running until now', () => {
    expect(momentLabel({ ...moment, end: null }, TZ)).toBe('Sat Dec 5 · 6:41 PM – now · Dashbird delivery');
  });

  it('names both days when a moment crosses midnight', () => {
    expect(momentLabel({ ...moment, end: '2026-12-06T05:10:00Z' }, TZ))
      .toBe('Sat Dec 5 6:41 PM – Sun Dec 6 12:10 AM · Dashbird delivery');
  });
});

describe('humanizeCode', () => {
  it('turns snake_case codes into readable text, and leaves everything else alone', () => {
    expect(humanizeCode('in_the_works')).toBe('In the works');
    expect(humanizeCode('not_home')).toBe('Not home');
    expect(humanizeCode('a1_b2')).toBe('A1 b2');
    for (const same of ["Danny's Pizzeria", 'delivered', '22', '0042', 'Picked_Up', 'foo-bar_baz', '', '_lead', '1_a', '7:42 PM · in 12 min'])
      expect(humanizeCode(same)).toBe(same);
  });

  it('applies to a state shown in the editor', () => {
    expect(fieldShows(ent('in_the_works'), 'sensor.eta', null, NOW, TZ)).toEqual({ kind: 'value', text: 'In the works' });
  });
});

describe('previewReadout for an event card', () => {
  const ctx = { at: new Date('2026-12-06T00:30:00Z'), tz: 'UTC', mapKeyMissing: false };
  const card = (event: EventCard): Card =>
    ({ title: 'x', fields: [], highlight_field: null, image_entity: null, map: null, layout: 'event', event });

  it('says who it celebrates and when the song shows', () => {
    const text = previewReadout(card({ type: 'birthday', name: 'Robin', age: 7, player: { device_id: 'den' } }), ctx);
    expect(text).toContain('Robin turns 7.');
    expect(text).toContain('song');
    expect(text).not.toContain('Home Assistant');
  });

  it('says nothing about a song or an age that is not set', () => {
    const text = previewReadout(card({ type: 'birthday', name: 'Robin' }), ctx);
    expect(text).not.toMatch(/turns|song/);
  });

  it('says what a New Year card does, with and without an entity', () => {
    const base = 'Drawn at 12:30 AM. Counts down to midnight, then shows fireworks.';
    expect(previewReadout(card({ type: 'new_year', entity: null, playback_delay_s: 5 }), ctx)).toBe(base);
    expect(previewReadout(card({ type: 'new_year', entity: 'input_boolean.party', playback_delay_s: 5 }), ctx))
      .toBe(`${base} Also celebrates while input_boolean.party is on.`);
  });
});

describe('previewReadout for a briefing card', () => {
  it('says the director drew it, and counts the picked items', () => {
    const card: Card = {
      title: 'Morning', fields: [], highlight_field: null, image_entity: null, map: null, layout: 'briefing',
      briefing: { temperature_unit: 'celsius', items: [{ entity_id: 'sensor.a', label: null }] },
    };
    expect(previewReadout(card, { at: NOW, tz: TZ, mapKeyMissing: false }))
      .toBe('Drawn at 7:30 PM. The weather, the next three days, today’s events and 1 Home Assistant item.');
  });
});

describe('cardSourceFoot', () => {
  it.each(['info', 'delivery', 'progress', undefined] as const)('says a %s card is drawn from Home Assistant', (layout) => {
    expect(cardSourceFoot(layout)).toBe('A card is drawn by the director from Home Assistant. It has no stream URL and no crop.');
  });

  it.each(['agenda', 'briefing'] as const)('does not tie a %s card to Home Assistant', (layout) => {
    expect(cardSourceFoot(layout)).toBe('A card is drawn by the director. It has no stream URL and no crop.');
  });
});
