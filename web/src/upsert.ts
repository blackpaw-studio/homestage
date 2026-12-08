// Saving one item from an editor into its list.

export type Upsert<T> = { readonly kind: 'ok'; readonly items: readonly T[] } | { readonly kind: 'deleted' };

/**
 * A new item (null id) appends; a saved one replaces itself in place. A saved item missing from
 * the list was deleted elsewhere: that is reported, never re-added under its old id.
 */
export function upsertItem<T extends { readonly id: string | null }>(items: readonly T[], item: T): Upsert<T> {
  if (item.id === null) return { kind: 'ok', items: [...items, item] };
  const at = items.findIndex((x) => x.id === item.id);
  return at < 0 ? { kind: 'deleted' } : { kind: 'ok', items: items.map((x, i) => (i === at ? item : x)) };
}

export const asNew = <T extends { readonly id: string | null }>(item: T): T => ({ ...item, id: null });
