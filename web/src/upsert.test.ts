import { describe, expect, it } from 'vitest';
import { asNew, upsertItem } from './upsert';

interface Item { readonly id: string | null; readonly name: string }
const list: readonly Item[] = [{ id: 'a', name: 'A' }, { id: 'b', name: 'B' }];

describe('upsertItem', () => {
  it('replaces a saved item in place and appends a new one', () => {
    expect(upsertItem(list, { id: 'b', name: 'B2' })).toEqual({ kind: 'ok', items: [list[0], { id: 'b', name: 'B2' }] });
    expect(upsertItem(list, { id: null, name: 'C' })).toEqual({ kind: 'ok', items: [...list, { id: null, name: 'C' }] });
  });

  it('never brings back an item deleted elsewhere under its old id', () => {
    expect(upsertItem(list, { id: 'gone', name: 'Gone' })).toEqual({ kind: 'deleted' });
  });

  it('saving it as new strips the id, so it appends', () => {
    expect(upsertItem(list, asNew({ id: 'gone', name: 'Gone' }))).toEqual({ kind: 'ok', items: [...list, { id: null, name: 'Gone' }] });
  });
});
