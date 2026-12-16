import { describe, expect, it } from 'vitest';
import type { HaEntity } from './api';
import type { EntityInput, EntityPick } from './gallery';
import { deepFreeze } from './galleryBase';
import { applyPrefill, candidatesFor, findSiblings, prefixOf, searchPlan, withoutPrefill } from './galleryPrefill';

const STATUS: EntityInput = { key: 'status', label: 'Status', noun: 'a status', domains: ['sensor'], anchor: true, prefill: ['order_status', 'status'] };
const ETA: EntityInput = { key: 'eta', label: 'Arrives', noun: 'an ETA', domains: ['sensor'], prefill: ['eta', 'eta_window_end'] };
const PIN: EntityInput = { key: 'pin', label: 'PIN', noun: 'a PIN', domains: ['sensor'], optional: true, prefill: ['dropoff_pin', 'pin'] };
const COURIER: EntityInput = { key: 'courier', label: 'Courier', noun: 'a tracker', domains: ['device_tracker'], optional: true, prefill: ['device_tracker.courier'] };
const BACKDROP: EntityInput = { key: 'backdrop', label: 'Backdrop', noun: 'a camera', domains: ['camera', 'image'], optional: true, prefill: ['camera.camera', 'image.cover_image'] };
const NOTE: EntityInput = { key: 'note', label: 'Note', noun: 'a note', domains: ['sensor'], optional: true };
const INPUTS = deepFreeze([STATUS, ETA, PIN, COURIER]);

const ent = (entity_id: string, extra: Partial<HaEntity> = {}): HaEntity => ({ entity_id, name: entity_id.split('.')[1] ?? '', state: 'x', ...extra });
const ANCHOR: EntityPick = { entity_id: 'sensor.food_order_status', name: 'Food order status' };
const none = new Set<string>();

describe('prefixOf', () => {
  it('strips the longest status suffix from the object id', () => {
    expect(prefixOf('sensor.food_order_status', ['status', 'order_status'])).toBe('food_');
    expect(prefixOf('sensor.printer_print_status', ['print_status', 'status'])).toBe('printer_');
  });

  it('is null when no suffix matches or nothing would be left', () => {
    expect(prefixOf('sensor.food_order', ['order_status', 'status'])).toBeNull();
    expect(prefixOf('sensor.status', ['status'])).toBeNull();
    expect(prefixOf('sensor.order_status', ['order_status', 'status'])).toBeNull();
  });
});

describe('candidatesFor', () => {
  it('tries a bare suffix in each domain, and a qualified one in its own, in order', () => {
    expect(candidatesFor(ETA, 'food_')).toEqual(['sensor.food_eta', 'sensor.food_eta_window_end']);
    expect(candidatesFor(BACKDROP, 'printer_')).toEqual(['camera.printer_camera', 'image.printer_cover_image']);
    expect(candidatesFor(NOTE, 'food_')).toEqual([]);
  });
});

describe('searchPlan', () => {
  it('searches each candidate by its full object id in its domain, once', () => {
    const repeat: EntityInput = { ...PIN, key: 'pin2', prefill: ['pin'] };
    expect(searchPlan([STATUS, ETA, COURIER, BACKDROP, PIN, repeat], 'food_')).toEqual([
      { domain: 'sensor', q: 'food_eta' }, { domain: 'sensor', q: 'food_eta_window_end' },
      { domain: 'device_tracker', q: 'food_courier' },
      { domain: 'camera', q: 'food_camera' }, { domain: 'image', q: 'food_cover_image' },
      { domain: 'sensor', q: 'food_dropoff_pin' }, { domain: 'sensor', q: 'food_pin' },
    ]);
  });
});

describe('findSiblings', () => {
  const SEARCH_CAP = 50; // the server's /api/ha/entities limit
  const TASK: EntityInput = { key: 'task', label: 'Detail', noun: 'a detail', domains: ['sensor'], optional: true, prefill: ['task_name'] };
  const decoys = Array.from({ length: 60 }, (_, n) => ent(`sensor.printer_a${String(n).padStart(2, '0')}`));
  const catalog = [...decoys, ent('sensor.printer_task_name', { name: 'Task' })];
  /** Like the server: substring match on the id, in its domain, sorted by id, capped. */
  const search = async (q: string, domain: string) => catalog
    .filter((e) => e.entity_id.startsWith(`${domain}.`) && e.entity_id.includes(q))
    .sort((a, b) => a.entity_id.localeCompare(b.entity_id))
    .slice(0, SEARCH_CAP);

  it('finds a sibling behind more than a search page of other entities under the prefix', async () => {
    const found = await findSiblings(search, [TASK], 'printer_');
    expect(applyPrefill({}, [TASK], 'printer_', found, none).task?.entity_id).toBe('sensor.printer_task_name');
  });
});

describe('applyPrefill', () => {
  const found = deepFreeze([
    ent('sensor.food_eta_window_end'), ent('sensor.food_eta', { name: 'Food ETA' }), ent('sensor.food_pin', { options: ['a'] }),
    ent('device_tracker.food_courier'), ent('sensor.food_order_status'), ent('sensor.other_eta'),
  ]);
  const entities = deepFreeze({ status: ANCHOR });

  it('fills each role with its first sibling in suffix order, keeping the name and options', () => {
    expect(applyPrefill(entities, INPUTS, 'food_', found, none)).toEqual({
      status: ANCHOR,
      eta: { entity_id: 'sensor.food_eta', name: 'Food ETA' },
      pin: { entity_id: 'sensor.food_pin', name: 'food_pin', options: ['a'] },
      courier: { entity_id: 'device_tracker.food_courier', name: 'food_courier' },
    });
  });

  it('skips a role with no sibling', () => {
    const out = applyPrefill(entities, INPUTS, 'food_', [ent('sensor.food_eta')], none);
    expect(Object.keys(out)).toEqual(['status', 'eta']);
  });

  it('never overwrites a touched role, even one the user cleared', () => {
    const out = applyPrefill({ ...entities, eta: null }, INPUTS, 'food_', found, new Set(['eta', 'pin']));
    expect(out.eta).toBeNull();
    expect(out.pin).toBeUndefined();
    expect(out.courier?.entity_id).toBe('device_tracker.food_courier');
  });

  it('leaves a role that already has a value alone', () => {
    const mine: EntityPick = { entity_id: 'sensor.other_eta', name: 'Other' };
    expect(applyPrefill({ ...entities, eta: mine }, INPUTS, 'food_', found, none).eta).toBe(mine);
  });

  it('never fills the anchor', () => {
    expect(applyPrefill({}, INPUTS, 'food_', found, none).status).toBeUndefined();
  });

  it('fills nothing for an empty prefix or siblings of another prefix', () => {
    expect(applyPrefill(entities, INPUTS, '', found, none)).toEqual(entities);
    expect(applyPrefill(entities, INPUTS, 'drink_', found, none)).toEqual(entities);
  });

  it('fills a domain-qualified role from its own domain only', () => {
    const out = applyPrefill({}, [BACKDROP], 'printer_', [ent('image.printer_camera'), ent('image.printer_cover_image')], none);
    expect(out.backdrop?.entity_id).toBe('image.printer_cover_image');
  });

  it('returns a new object and mutates nothing', () => {
    const out = applyPrefill(entities, INPUTS, 'food_', found, none);
    expect(out).not.toBe(entities);
  });
});

describe('withoutPrefill', () => {
  it('drops what prefill filled (untouched, non-anchor) and keeps the anchor and every manual pick', () => {
    const mine: EntityPick = { entity_id: 'sensor.other_eta', name: 'Other' };
    const filled = deepFreeze({ status: ANCHOR, eta: mine, pin: { entity_id: 'sensor.food_pin', name: 'PIN' }, courier: null });
    expect(withoutPrefill(filled, INPUTS, new Set(['eta', 'courier']))).toEqual({ status: ANCHOR, eta: mine, courier: null });
  });
});
