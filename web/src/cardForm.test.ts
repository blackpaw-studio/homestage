import { describe, expect, it } from 'vitest';
import type { Card, EventCard } from './api';
import {
  MAX_CARD_FIELDS,
  MAX_PROGRESS_DETAILS,
  addDetail,
  addField,
  cardEntityIds,
  cardSummary,
  emptyCard,
  emptyField,
  moveDetail,
  moveField,
  removeDetail,
  removeField,
  setField,
  setImage,
  setLayout,
  setProgressDetail,
  setProgressRole,
  setRole,
  toCardPayload,
  validateCard,
} from './cardForm';
import { messageCount, messagesError, messagesText, setEventDelay, setEventEntity, setEventMessages, setEventType } from './eventForm';

const field = (label: string, entity_id = `sensor.${label.toLowerCase()}`) => ({ label, entity_id, attribute: null });

const CARD: Card = {
  title: 'Dinner from Joe’s Pizza',
  fields: [field('Status'), field('ETA'), field('PIN')],
  highlight_field: 2,
  image_entity: 'image.courier_photo',
  map: { tracker_entity: 'device_tracker.courier' },
};

describe('emptyCard', () => {
  it('starts with no title and one blank field to fill in', () => {
    expect(emptyCard()).toEqual({ title: '', fields: [emptyField()], highlight_field: null, image_entity: null, map: null });
  });
});

describe('addField', () => {
  it('appends a blank field without touching the original', () => {
    const out = addField(CARD);
    expect(out.fields).toHaveLength(4);
    expect(out.fields[3]).toEqual(emptyField());
    expect(CARD.fields).toHaveLength(3);
  });

  it('stops at the server’s limit of 8', () => {
    const full: Card = { ...CARD, fields: Array.from({ length: MAX_CARD_FIELDS }, (_, i) => field(`F${i}`)) };
    expect(addField(full)).toBe(full);
  });
});

describe('removeField', () => {
  it('clears the highlight when its field goes', () => {
    expect(removeField(CARD, 2)).toMatchObject({ fields: [field('Status'), field('ETA')], highlight_field: null });
  });

  it('keeps the highlight on the same field when an earlier one goes', () => {
    expect(removeField(CARD, 0).highlight_field).toBe(1);
  });

  it('leaves the highlight alone when a later one goes', () => {
    expect(removeField({ ...CARD, highlight_field: 0 }, 2).highlight_field).toBe(0);
  });
});

describe('moveField', () => {
  it('moves a field and the highlight follows it', () => {
    const out = moveField(CARD, 2, 0);
    expect(out.fields.map((f) => f.label)).toEqual(['PIN', 'Status', 'ETA']);
    expect(out.highlight_field).toBe(0);
  });

  it('keeps the highlight on its field when another moves past it', () => {
    const out = moveField({ ...CARD, highlight_field: 1 }, 0, 2);
    expect(out.fields.map((f) => f.label)).toEqual(['ETA', 'PIN', 'Status']);
    expect(out.highlight_field).toBe(0);
  });

  it('ignores moves off either end', () => {
    expect(moveField(CARD, 0, -1)).toBe(CARD);
    expect(moveField(CARD, 2, 3)).toBe(CARD);
  });
});

describe('setField', () => {
  it('replaces one field’s values', () => {
    expect(setField(CARD, 1, { attribute: 'eta_at' }).fields[1]).toEqual({ ...field('ETA'), attribute: 'eta_at' });
  });
});

describe('validateCard', () => {
  it('accepts a complete card', () => {
    expect(validateCard(CARD)).toEqual({});
  });

  it('names fields by their server paths', () => {
    const bad: Card = {
      title: '  ',
      fields: [{ label: '', entity_id: 'sensor.x', attribute: null }, { label: 'ETA', entity_id: 'Sensor X', attribute: 'Bad Attr' }],
      highlight_field: 5,
      image_entity: 'sensor.photo',
      map: { tracker_entity: 'nope' },
    };
    expect(Object.keys(validateCard(bad)).sort()).toEqual([
      'card.fields.0.label', 'card.fields.1.attribute', 'card.fields.1.entity_id', 'card.highlight_field',
      'card.image_entity', 'card.map.tracker_entity', 'card.title',
    ]);
  });

  it('limits the title to 60 and labels to 30 characters after trimming', () => {
    expect(validateCard({ ...CARD, title: 'a'.repeat(61) })).toHaveProperty(['card.title']);
    expect(validateCard({ ...CARD, title: ` ${'a'.repeat(60)} ` })).toEqual({});
    expect(validateCard({ ...CARD, fields: [field('a'.repeat(31), 'sensor.a')], highlight_field: null }))
      .toHaveProperty(['card.fields.0.label']);
  });

  it('asks for an entity on a field that has a label but none picked', () => {
    expect(validateCard({ ...CARD, fields: [{ label: 'PIN', entity_id: '', attribute: null }], highlight_field: null }))
      .toEqual({ 'card.fields.0.entity_id': expect.any(String) });
  });

  it('ignores blank field rows, which are dropped on save', () => {
    expect(validateCard({ ...CARD, fields: [...CARD.fields, emptyField()] })).toEqual({});
  });
});

describe('toCardPayload', () => {
  it('trims text, drops blank rows and keeps the highlight on its field', () => {
    const draft: Card = {
      ...CARD,
      title: ' Dinner ',
      fields: [emptyField(), { label: ' PIN ', entity_id: ' sensor.pin ', attribute: '' }],
      highlight_field: 1,
    };
    expect(toCardPayload(draft)).toEqual({
      ...CARD,
      title: 'Dinner',
      fields: [{ label: 'PIN', entity_id: 'sensor.pin', attribute: null }],
      highlight_field: 0,
    });
  });

  it('drops a highlight that points at a blank row', () => {
    expect(toCardPayload({ ...CARD, fields: [field('A'), emptyField()], highlight_field: 1 }).highlight_field).toBeNull();
  });
});

describe('cardSummary', () => {
  it('says it is a card and what it shows', () => {
    expect(cardSummary(CARD)).toBe('Card · 3 fields · picture · map');
    expect(cardSummary({ ...CARD, fields: [field('A')], image_entity: null, map: null })).toBe('Card · 1 field');
  });
});

describe('cardEntityIds', () => {
  it('lists every picked entity once, so the editor can look up names and attributes', () => {
    expect(cardEntityIds({ ...CARD, fields: [...CARD.fields, field('Again', 'sensor.status'), emptyField()] })).toEqual([
      'sensor.status', 'sensor.eta', 'sensor.pin', 'image.courier_photo', 'device_tracker.courier',
    ]);
  });
});

// ---- the delivery layout ------------------------------------------------------------------------

const PHASES = { out_for_delivery: 'on_the_way', arriving_soon: 'nearby' } as const;
const DELIVERY: Card = {
  ...CARD,
  fields: [field('Status'), field('ETA'), field('From'), field('PIN')],
  highlight_field: null,
  image_entity: null,
  layout: 'delivery',
  delivery: { roles: { status: 0, eta: 1, origin: 2, pin: 3 }, status_phases: PHASES },
};

describe('setLayout', () => {
  it('turns a card into a delivery card with no roles yet, dropping the highlight and picture', () => {
    const out = setLayout(CARD, 'delivery');
    expect(out).toMatchObject({ layout: 'delivery', highlight_field: null, image_entity: null });
    expect(out.delivery).toEqual({ roles: { status: null, eta: null, origin: null, pin: null }, status_phases: {} });
  });

  it('back to info keeps the delivery block on the draft only', () => {
    const out = setLayout(DELIVERY, 'info');
    expect(out.layout).toBe('info');
    expect(out.delivery).toEqual(DELIVERY.delivery);
  });
});

describe('delivery roles follow their fields', () => {
  it('shift down when an earlier field is deleted', () => {
    const withExtra = { ...DELIVERY, fields: [field('Note'), ...DELIVERY.fields],
      delivery: { ...DELIVERY.delivery!, roles: { status: 1, eta: 2, origin: 3, pin: 4 } } };
    expect(removeField(withExtra, 0).delivery?.roles).toEqual({ status: 0, eta: 1, origin: 2, pin: 3 });
  });

  it('clear when their own field is deleted', () => {
    expect(removeField(DELIVERY, 2).delivery?.roles).toEqual({ status: 0, eta: 1, origin: null, pin: 2 });
  });

  it('move with their field when fields are reordered', () => {
    expect(moveField(DELIVERY, 3, 0).delivery?.roles).toEqual({ status: 1, eta: 2, origin: 3, pin: 0 });
  });

  it('set from the role selects', () => {
    expect(setRole(DELIVERY, 'pin', null).delivery?.roles.pin).toBeNull();
    expect(setRole(DELIVERY, 'origin', 0).delivery?.roles.origin).toBe(0);
  });
});

describe('validateCard, delivery', () => {
  it('needs the status and ETA fields', () => {
    const errors = validateCard({ ...DELIVERY, delivery: { ...DELIVERY.delivery!, roles: { status: null, eta: null, origin: null, pin: null } } });
    expect(errors['card.delivery.roles.status']).toBeTruthy();
    expect(errors['card.delivery.roles.eta']).toBeTruthy();
  });

  it('rejects a role on a blank row', () => {
    const blankPin = { ...DELIVERY, fields: [...DELIVERY.fields.slice(0, 3), emptyField()] };
    expect(validateCard(blankPin)['card.delivery.roles.pin']).toBeTruthy();
  });

  it('accepts a complete delivery card', () => {
    expect(validateCard(DELIVERY)).toEqual({});
  });
});

describe('toCardPayload, delivery', () => {
  it('round-trips layout and delivery, roles re-pointed past dropped blank rows', () => {
    const draft = { ...DELIVERY, fields: [emptyField(), ...DELIVERY.fields],
      delivery: { ...DELIVERY.delivery!, roles: { status: 1, eta: 2, origin: 3, pin: 4 } } };
    const out = toCardPayload(draft);
    expect(out.layout).toBe('delivery');
    expect(out.delivery).toEqual(DELIVERY.delivery);
    expect(toCardPayload(out)).toEqual(out);
  });

  it('keeps an info card’s payload free of layout keys', () => {
    const out = toCardPayload(CARD);
    expect('layout' in out).toBe(false);
    expect('delivery' in out).toBe(false);
  });
});

describe('setLayout keeps the delivery block while the draft is Info', () => {
  it('restores the status mapping and roles when switched back', () => {
    const back = setLayout(setLayout(DELIVERY, 'info'), 'delivery');
    expect(back.delivery).toEqual(DELIVERY.delivery);
  });

  it('never sends the held block for an Info card', () => {
    const out = toCardPayload(setLayout(DELIVERY, 'info'));
    expect('delivery' in out).toBe(false);
    expect('layout' in out).toBe(false);
  });

  it('does not validate held delivery roles on an Info card', () => {
    const held = setLayout({ ...DELIVERY, delivery: { ...DELIVERY.delivery!, roles: { status: null, eta: null, origin: null, pin: null } } }, 'info');
    expect(Object.keys(validateCard(held)).filter((k) => k.startsWith('card.delivery'))).toEqual([]);
  });
});

// ---- the progress layout ------------------------------------------------------------------------

const PROGRESS: Card = {
  title: 'Laundry',
  fields: [field('Done'), field('Started'), field('Progress'), field('Cycle'), field('Program')],
  highlight_field: null,
  image_entity: null,
  map: null,
  layout: 'progress',
  progress: { end: 0, start: 1, percent: 2, details: [3, 4] },
};
const NO_PROGRESS = { end: null, start: null, percent: null, details: [] };

describe('setLayout, three ways', () => {
  it('turns a card into a progress card with no roles yet, dropping highlight and map but keeping the picture', () => {
    const out = setLayout(CARD, 'progress');
    expect(out).toMatchObject({ layout: 'progress', highlight_field: null, image_entity: 'image.courier_photo', map: null });
    expect(out.progress).toEqual(NO_PROGRESS);
  });

  it('keeps the inactive blocks on the draft so switching back restores them', () => {
    expect(setLayout(setLayout(PROGRESS, 'info'), 'progress').progress).toEqual(PROGRESS.progress);
    const viaDelivery = setLayout(setLayout(PROGRESS, 'delivery'), 'progress');
    expect(viaDelivery.progress).toEqual(PROGRESS.progress);
    expect(setLayout(viaDelivery, 'delivery').delivery).toEqual({ roles: { status: null, eta: null, origin: null, pin: null }, status_phases: {} });
  });

  it('is a no-op when the layout is already chosen', () => {
    expect(setLayout(PROGRESS, 'progress')).toBe(PROGRESS);
  });
});

describe('a progress card keeps its picture or camera', () => {
  it('survives switching layouts, except into delivery', () => {
    const withCamera: Card = { ...PROGRESS, image_entity: 'camera.printer' };
    expect(setLayout(setLayout(withCamera, 'info'), 'progress').image_entity).toBe('camera.printer');
    expect(setLayout(withCamera, 'delivery').image_entity).toBeNull();
  });

  it('is sent with the progress payload', () => {
    expect(toCardPayload({ ...PROGRESS, image_entity: 'camera.printer' })).toMatchObject({ layout: 'progress', image_entity: 'camera.printer' });
  });
});

describe('the picture entity', () => {
  it.each(['image.courier_photo', 'camera.printer'])('accepts %s', (id) => {
    expect(validateCard({ ...CARD, image_entity: id })).toEqual({});
    expect(validateCard({ ...PROGRESS, image_entity: id })).toEqual({});
  });

  it.each(['sensor.photo', 'cameras.printer', 'camera', 'Camera.Printer'])('rejects %s with a message naming both kinds', (id) => {
    expect(validateCard({ ...PROGRESS, image_entity: id })['card.image_entity']).toBe('Pick an image or camera entity.');
  });
});

describe('image_crop', () => {
  const CROPPED: Card = { ...PROGRESS, image_entity: 'camera.printer', image_crop: { x: 40, y: 20, size: 600 } };

  it('is sent for a progress card with a picture, and for nothing else', () => {
    expect(toCardPayload(CROPPED).image_crop).toEqual({ x: 40, y: 20, size: 600 });
    expect('image_crop' in toCardPayload({ ...CROPPED, image_entity: null })).toBe(false);
    expect('image_crop' in toCardPayload(setLayout(CROPPED, 'info'))).toBe(false);
    expect('image_crop' in toCardPayload(PROGRESS)).toBe(false);
    expect('image_crop' in toCardPayload({ ...PROGRESS, image_crop: null })).toBe(false);
  });

  it('is dropped with the picture when the card turns into a delivery card', () => {
    expect(setLayout(CROPPED, 'delivery').image_crop).toBeNull();
  });

  it('follows the picture: a different entity or none clears it, the same one keeps it', () => {
    expect(setImage(CROPPED, 'camera.printer').image_crop).toEqual(CROPPED.image_crop);
    expect(setImage(CROPPED, 'camera.other')).toMatchObject({ image_entity: 'camera.other', image_crop: null });
    expect(setImage(CROPPED, null)).toMatchObject({ image_entity: null, image_crop: null });
    expect('image_crop' in setImage(PROGRESS, 'camera.printer')).toBe(false); // nothing to clear: no new key, no phantom change
  });

  it('is checked for whole, even, non-negative pixels under its own paths', () => {
    expect(validateCard(CROPPED)).toEqual({});
    const bad = validateCard({ ...CROPPED, image_crop: { x: 41, y: -2, size: 0 } });
    expect(Object.keys(bad).sort()).toEqual(['card.image_crop.size', 'card.image_crop.x', 'card.image_crop.y']);
    expect(validateCard({ ...CROPPED, image_crop: { x: 0, y: 0, size: 601 } })['card.image_crop.size']).toBe('Must be even.');
  });
});

describe('progress roles follow their fields', () => {
  it('shift down when an earlier field is deleted', () => {
    expect(removeField(PROGRESS, 0).progress).toEqual({ end: null, start: 0, percent: 1, details: [2, 3] });
  });

  it('drop a deleted detail and null a deleted end', () => {
    expect(removeField(PROGRESS, 3).progress?.details).toEqual([3]);
    expect(removeField(PROGRESS, 0).progress?.end).toBeNull();
  });

  it('move with their field when fields are reordered', () => {
    expect(moveField(PROGRESS, 4, 0).progress).toEqual({ end: 1, start: 2, percent: 3, details: [4, 0] });
  });

  it('set from the role selects', () => {
    expect(setProgressRole(PROGRESS, 'start', null).progress?.start).toBeNull();
    expect(setProgressRole(PROGRESS, 'percent', 4).progress?.percent).toBe(4);
  });
});

describe('progress details', () => {
  it('add up to three, never the same field twice', () => {
    const one = addDetail(setLayout(CARD, 'progress'), 1);
    expect(addDetail(one, 1).progress?.details).toEqual([1]);
    const full = addDetail(addDetail(addDetail(one, 0), 2), 3);
    expect(full.progress?.details).toEqual([1, 0, 2]);
    expect(full.progress?.details).toHaveLength(MAX_PROGRESS_DETAILS);
  });

  it('re-point one, refusing a field another detail already holds', () => {
    expect(setProgressDetail(PROGRESS, 0, 2).progress?.details).toEqual([2, 4]);
    expect(setProgressDetail(PROGRESS, 0, 4)).toBe(PROGRESS);
  });

  it('remove by position and reorder', () => {
    expect(removeDetail(PROGRESS, 0).progress?.details).toEqual([4]);
    expect(moveDetail(PROGRESS, 0, 1).progress?.details).toEqual([4, 3]);
    expect(moveDetail(PROGRESS, 0, 5)).toBe(PROGRESS);
  });
});

describe('validateCard, progress', () => {
  it('needs the end field', () => {
    expect(validateCard({ ...PROGRESS, progress: NO_PROGRESS })['card.progress.end']).toBeTruthy();
  });

  it('rejects a role or detail on a blank row', () => {
    const blank = { ...PROGRESS, fields: [...PROGRESS.fields.slice(0, 4), emptyField()] };
    expect(validateCard(blank)['card.progress.details.1']).toBeTruthy();
    expect(validateCard({ ...blank, progress: { ...PROGRESS.progress!, start: 4 } })['card.progress.start']).toBeTruthy();
  });

  it('accepts a complete progress card', () => {
    expect(validateCard(PROGRESS)).toEqual({});
  });

  it('does not validate held progress roles on another layout', () => {
    const held = setLayout({ ...PROGRESS, progress: NO_PROGRESS }, 'info');
    expect(Object.keys(validateCard(held)).filter((k) => k.startsWith('card.progress'))).toEqual([]);
  });
});

describe('toCardPayload, one block per layout', () => {
  it('sends the progress block, re-pointed past dropped blank rows', () => {
    const draft = { ...PROGRESS, fields: [emptyField(), ...PROGRESS.fields],
      progress: { end: 1, start: 2, percent: 3, details: [4, 5] } };
    const out = toCardPayload(draft);
    expect(out.layout).toBe('progress');
    expect(out.progress).toEqual(PROGRESS.progress);
    expect('delivery' in out).toBe(false);
    expect(toCardPayload(out)).toEqual(out);
  });

  it('never sends a held block for another layout', () => {
    for (const layout of ['info', 'delivery'] as const) {
      const out = toCardPayload(setLayout(PROGRESS, layout));
      expect('progress' in out).toBe(false);
    }
    expect('delivery' in toCardPayload(PROGRESS)).toBe(false);
  });

  it('leaves info and delivery payloads exactly as before', () => {
    expect(Object.keys(toCardPayload(CARD)).sort()).toEqual(['fields', 'highlight_field', 'image_entity', 'map', 'title']);
    expect(toCardPayload(DELIVERY)).toEqual({ ...DELIVERY, title: DELIVERY.title });
  });
});

describe('an agenda card', () => {
  const FULL: Card = { ...CARD, highlight_field: 0, image_entity: 'camera.porch', map: { tracker_entity: 'device_tracker.car' } };

  it('keeps the draft’s fields while the layout is Agenda, so switching back restores them', () => {
    expect(setLayout(setLayout(FULL, 'agenda'), 'info')).toEqual({ ...FULL, layout: 'info' });
  });

  it('checks the title and nothing it does not show', () => {
    const blank = { ...setLayout(FULL, 'agenda'), fields: [emptyField()], highlight_field: 0, image_entity: 'nope' };
    expect(validateCard({ ...blank, title: '  ' })).toEqual({ 'card.title': 'Give the card a title.' });
    expect(validateCard({ ...blank, title: 'Up Next' })).toEqual({});
  });

  it('is sent as its layout and a title alone', () => {
    expect(toCardPayload({ ...setLayout(FULL, 'agenda'), title: ' Up Next ' })).toEqual({
      title: 'Up Next', fields: [], highlight_field: null, image_entity: null, map: null, layout: 'agenda',
    });
  });

  it('is listed as an agenda, not as a card of fields', () => {
    expect(cardSummary(setLayout(FULL, 'agenda'))).toBe('Agenda');
  });

  it('reads no entities of its own', () => {
    expect(cardEntityIds(setLayout(FULL, 'agenda'))).toEqual([]);
  });
});

describe('event cards', () => {
  const event = (patch: Partial<EventCard> = {}): Card => {
    const card = setLayout(CARD, 'event');
    return { ...card, event: { type: 'birthday', name: '', ...card.event, ...patch } };
  };

  it('starts with a birthday and no name, age or player', () => {
    expect(setLayout(CARD, 'event').event).toEqual({ type: 'birthday', name: '' });
  });

  it('keeps the rest of the draft while the layout is switched away and back', () => {
    const typed = event({ name: 'Robin', age: 7 });
    const back = setLayout(setLayout(typed, 'info'), 'event');
    expect(back).toEqual(typed);
    expect(back.fields).toEqual(CARD.fields);
  });

  it('never sends the event block for another layout', () => {
    expect(toCardPayload(setLayout(event({ name: 'Robin' }), 'info'))).toEqual(toCardPayload(CARD));
  });

  it('sends the name as the title and leaves out an unset age and player', () => {
    expect(toCardPayload(event({ name: '  Robin ' }))).toEqual({
      title: 'Robin’s birthday', fields: [], highlight_field: null, image_entity: null, map: null,
      layout: 'event', event: { type: 'birthday', name: 'Robin' },
    });
  });

  it('sends the age and the picked player', () => {
    const payload = toCardPayload(event({ name: 'Robin', age: 7, player: { entity_id: 'media_player.den' } }));
    expect(payload.event).toEqual({ type: 'birthday', name: 'Robin', age: 7, player: { entity_id: 'media_player.den' } });
  });

  it('leaves out a player backend with nothing picked', () => {
    expect(toCardPayload(event({ name: 'Robin', player: { entity_id: '' } })).event).not.toHaveProperty('player');
  });

  it('needs only a name, not a title or fields', () => {
    expect(validateCard({ ...event({ name: 'Robin' }), title: '' })).toEqual({});
  });

  it.each([
    [{ name: '   ' }, 'card.event.name'],
    [{ name: 'R'.repeat(25) }, 'card.event.name'],
    [{ name: 'Ro\nbin' }, 'card.event.name'],
    [{ name: 'Robin', age: 0 }, 'card.event.age'],
    [{ name: 'Robin', age: 121 }, 'card.event.age'],
    [{ name: 'Robin', age: 2.5 }, 'card.event.age'],
  ])('reports %o on the server’s path', (patch, path) => {
    expect(Object.keys(validateCard(event(patch)))).toEqual([path]);
  });

  it('counts a name the way the server does, by characters', () => {
    expect(validateCard(event({ name: '🎈'.repeat(24) }))).toEqual({});
  });

  describe('fine print', () => {
    const typed = (text: string): Card => {
      const card = event({ name: 'Robin' });
      return { ...card, event: setEventMessages(card.event!, text) };
    };

    it('sends one message per line, without blank lines or extra spaces', () => {
      expect(toCardPayload(typed(' Cake  at three.\n\n  \nGames at four.\n')).event?.messages)
        .toEqual(['Cake at three.', 'Games at four.']);
    });

    it('leaves messages out when every line is blank', () => {
      expect(toCardPayload(typed(' \n\n')).event).not.toHaveProperty('messages');
      expect(typed('').event).not.toHaveProperty('messages');
    });

    it('keeps what was typed, blank lines too, while the layout is switched away and back', () => {
      const text = 'Cake at three.\n\nGames at ';
      const back = setLayout(setLayout(typed(text), 'info'), 'event');
      expect(messagesText(back.event!)).toBe(text);
    });

    it('allows 40 messages of 100 characters, not counting blank lines', () => {
      const card = typed(Array(40).fill('🎈'.repeat(100)).join('\n\n'));
      expect(messageCount(card.event!)).toBe(40);
      expect(validateCard(card)).toEqual({});
      expect(Object.keys(validateCard(typed(Array(41).fill('Cake.').join('\n'))))).toEqual(['card.event.messages']);
    });

    it.each([['R'.repeat(101)], ['Ca\u0000ke']])('reports a bad message on the server’s path and names its line', (bad) => {
      const card = typed(`Cake.\n\n${bad}`);
      const errors = validateCard(card);
      expect(Object.keys(errors)).toEqual(['card.event.messages.1']);
      expect(messagesError(card.event!, errors)).toMatch(/^Line 3: /);
    });

    it('names the line of an error the server found, and shows one about the whole list as it is', () => {
      const { event: draft } = typed('\nCake.\nGames.');
      expect(messagesError(draft!, { 'card.event.messages.1': 'Too odd.' })).toBe('Line 3: Too odd.');
      expect(messagesError(draft!, { 'card.event.messages': 'Too many.' })).toBe('Too many.');
      expect(messagesError(draft!, { 'card.event.name': 'Type a name.' })).toBeNull();
    });
  });

  it('summarises the card and reads only its Home Assistant player', () => {
    const card = event({ name: 'Robin', player: { entity_id: 'media_player.den' } });
    expect(cardSummary(card)).toBe('Event · Robin’s birthday');
    expect(cardEntityIds(card)).toEqual(['media_player.den']);
    expect(cardEntityIds(event({ name: 'Robin', player: { device_id: 'den' } }))).toEqual([]);
  });
});

describe('New Year event cards', () => {
  const SAVED: Card = {
    title: 'New Year', fields: [], highlight_field: null, image_entity: null, map: null, layout: 'event',
    event: { type: 'new_year', entity: 'input_boolean.party', playback_delay_s: 7.5 },
  };
  const newYear = (patch: Partial<EventCard> = {}): Card => ({ ...SAVED, event: { ...SAVED.event!, ...patch } });
  const birthday: Card = {
    ...setLayout(CARD, 'event'),
    event: { type: 'birthday', name: 'Robin', age: 7, player: { device_id: 'den' }, messages: ['Cake.'] },
  };

  it('starts with no entity and a 5 second delay, and nothing from a birthday is sent', () => {
    const switched = { ...birthday, event: setEventType(birthday.event!, 'new_year') };
    expect(toCardPayload(switched)).toEqual({ ...SAVED, event: { type: 'new_year', entity: null, playback_delay_s: 5 } });
  });

  it('sends nothing from New Year after switching back to a birthday, which keeps what was typed', () => {
    const there = setEventType(setEventDelay(setEventEntity(setEventType(birthday.event!, 'new_year'), 'switch.a'), 9), 'birthday');
    expect(toCardPayload({ ...birthday, event: there })).toEqual(toCardPayload(birthday));
  });

  it('switches a saved New Year card to a birthday that asks for a name', () => {
    const card = { ...SAVED, event: setEventType(SAVED.event!, 'birthday') };
    expect(Object.keys(validateCard(card))).toEqual(['card.event.name']);
  });

  it('saves a loaded card exactly as it was', () => {
    expect(toCardPayload(SAVED)).toEqual(SAVED);
    expect(toCardPayload(newYear({ entity: null, playback_delay_s: 0 }))).toEqual(newYear({ entity: null, playback_delay_s: 0 }));
    expect(validateCard(SAVED)).toEqual({});
  });

  it.each([0, 30])('allows a delay of %s seconds', (playback_delay_s) => {
    expect(validateCard(newYear({ playback_delay_s }))).toEqual({});
  });

  it.each([-1, 30.5, Number.NaN, null])('refuses a delay of %s', (playback_delay_s) => {
    expect(Object.keys(validateCard(newYear({ playback_delay_s })))).toEqual(['card.event.playback_delay_s']);
  });

  it('refuses a bad entity ID', () => {
    expect(Object.keys(validateCard(newYear({ entity: 'party time' })))).toEqual(['card.event.entity']);
  });

  it('summarises the card and reads only its entity', () => {
    expect(cardSummary(SAVED)).toBe('Event · New Year');
    expect(cardEntityIds(SAVED)).toEqual(['input_boolean.party']);
    expect(cardEntityIds(newYear({ entity: null }))).toEqual([]);
    expect(cardEntityIds({ ...SAVED, event: setEventType(birthday.event!, 'new_year') })).toEqual([]);
  });
});

describe('the briefing layout', () => {
  const items = [{ entity_id: 'sensor.packages', label: 'Packages' }];
  const draft = (): Card => {
    const card = setLayout({ ...CARD, title: ' Morning ' }, 'briefing', 'celsius');
    return { ...card, briefing: { ...card.briefing!, items } };
  };

  it('starts with the given unit and no items', () => {
    expect(setLayout(CARD, 'briefing', 'celsius').briefing).toEqual({ temperature_unit: 'celsius', items: [] });
  });

  it('sends only the briefing block', () => {
    expect(toCardPayload(draft())).toEqual({
      title: 'Morning', fields: [], highlight_field: null, image_entity: null, map: null, layout: 'briefing',
      briefing: { temperature_unit: 'celsius', items },
    });
    expect(toCardPayload(setLayout(draft(), 'info'))).not.toHaveProperty('briefing');
    expect(toCardPayload(setLayout(draft(), 'progress'))).not.toHaveProperty('briefing');
  });

  it('keeps the items through another layout and back', () => {
    expect(setLayout(setLayout(draft(), 'delivery'), 'briefing', 'fahrenheit').briefing).toEqual({ temperature_unit: 'celsius', items });
  });

  it('checks the title and items, not the fields it doesn’t use', () => {
    expect(validateCard({ ...draft(), fields: [field('')] })).toEqual({});
    const bad = { ...draft(), title: '', briefing: { temperature_unit: 'celsius' as const, items: [{ entity_id: 'nope', label: null }] } };
    expect(Object.keys(validateCard(bad))).toEqual(['card.title', 'card.briefing.items.0.entity_id']);
  });

  it('reads only its items and says what it is', () => {
    expect(cardEntityIds(draft())).toEqual(['sensor.packages']);
    expect(cardSummary(draft())).toBe('Morning briefing');
  });
});
