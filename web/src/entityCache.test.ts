import { describe, expect, it } from 'vitest';
import { entitiesOf, mergeNewest } from './entityCache';

const ent = (state: string) => ({ entity_id: 'sensor.eta', name: 'ETA', state });

describe('mergeNewest', () => {
  it('lets a refresh replace a stale picked copy', () => {
    const picked = { 'sensor.eta': { entity: ent('On the way'), at: 100 } };
    const out = mergeNewest(picked, { 'sensor.eta': { entity: ent('Delivered'), at: 200 } });
    expect(entitiesOf(out)['sensor.eta']?.state).toBe('Delivered');
  });

  it('keeps a pick made after a refresh request started', () => {
    const picked = { 'sensor.eta': { entity: ent('Picked'), at: 300 } };
    const out = mergeNewest(picked, { 'sensor.eta': { entity: ent('Older answer'), at: 200 } });
    expect(entitiesOf(out)['sensor.eta']?.state).toBe('Picked');
  });

  it('adds new ids and never changes its inputs', () => {
    const prev = { 'sensor.a': { entity: ent('1'), at: 1 } };
    const out = mergeNewest(prev, { 'sensor.b': { entity: ent('2'), at: 2 } });
    expect(Object.keys(out).sort()).toEqual(['sensor.a', 'sensor.b']);
    expect(Object.keys(prev)).toEqual(['sensor.a']);
  });
});
