// Rule priority order: pure moves that always return a new array.

const inRange = (length: number, i: number): boolean => Number.isInteger(i) && i >= 0 && i < length;

/** Move the item at `from` to index `to`, shifting the rest. Out-of-range indexes leave the order as is. */
export function moveTo<T>(items: readonly T[], from: number, to: number): T[] {
  if (!inRange(items.length, from) || !inRange(items.length, to)) return [...items];
  const rest = items.filter((_, i) => i !== from);
  return [...rest.slice(0, to), items[from] as T, ...rest.slice(to)];
}

export const moveUp = <T>(items: readonly T[], index: number): T[] => moveTo(items, index, index - 1);

export const moveDown = <T>(items: readonly T[], index: number): T[] => moveTo(items, index, index + 1);
