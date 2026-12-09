import { describe, expect, it, vi } from 'vitest';
import type { HaEntity } from './api';
import { searchDomains } from './entitySearch';

const ent = (entity_id: string): HaEntity => ({ entity_id, name: entity_id, state: '' });

describe('searchDomains', () => {
  it('asks once, unfiltered, when no domain is given', async () => {
    const search = vi.fn(async () => [ent('sensor.a')]);
    expect(await searchDomains(search, [])).toEqual([ent('sensor.a')]);
    expect(search.mock.calls).toEqual([[undefined]]);
  });

  it('asks once for a single domain', async () => {
    const search = vi.fn(async () => [ent('image.a')]);
    await searchDomains(search, ['image']);
    expect(search.mock.calls).toEqual([['image']]);
  });

  it('merges several domains in the order given, without repeating an entity', async () => {
    const found: Record<string, HaEntity[]> = { image: [ent('image.b'), ent('image.a')], camera: [ent('camera.p'), ent('image.a')] };
    const out = await searchDomains(async (d) => found[d ?? ''] ?? [], ['image', 'camera']);
    expect(out.map((e) => e.entity_id)).toEqual(['image.b', 'image.a', 'camera.p']);
  });

  it('fails when any one search fails', async () => {
    await expect(searchDomains(async (d) => { if (d === 'camera') throw new Error('x'); return []; }, ['image', 'camera'])).rejects.toThrow('x');
  });
});
