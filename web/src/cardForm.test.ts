import { describe, expect, it } from 'vitest';
import type { Card } from './api';
import {
  MAX_CARD_FIELDS,
  addField,
  cardEntityIds,
  cardSummary,
  emptyCard,
  emptyField,
  moveField,
  removeField,
  setField,
  setLayout,
  setRole,
  toCardPayload,
  validateCard,
} from './cardForm';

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
