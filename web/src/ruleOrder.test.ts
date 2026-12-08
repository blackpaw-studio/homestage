import { describe, expect, it } from 'vitest';
import { moveDown, moveTo, moveUp } from './ruleOrder';

const LIST = Object.freeze(['a', 'b', 'c', 'd']);

describe('ruleOrder', () => {
  it('moves one step up or down', () => {
    expect(moveUp(LIST, 2)).toEqual(['a', 'c', 'b', 'd']);
    expect(moveDown(LIST, 1)).toEqual(['a', 'c', 'b', 'd']);
  });

  it('stays put at both ends and for out-of-range indexes', () => {
    expect(moveUp(LIST, 0)).toEqual(LIST);
    expect(moveDown(LIST, 3)).toEqual(LIST);
    expect(moveUp(LIST, 9)).toEqual(LIST);
    expect(moveDown(LIST, -1)).toEqual(LIST);
    expect(moveTo(LIST, 1, 4)).toEqual(LIST);
    expect(moveTo(LIST, -1, 0)).toEqual(LIST);
    expect(moveTo(LIST, 1.5, 0)).toEqual(LIST);
  });

  it('moves an item to any position, shifting the rest', () => {
    expect(moveTo(LIST, 3, 0)).toEqual(['d', 'a', 'b', 'c']);
    expect(moveTo(LIST, 0, 3)).toEqual(['b', 'c', 'd', 'a']);
    expect(moveTo(LIST, 1, 1)).toEqual(LIST);
  });

  it('returns a new array and never mutates the input', () => {
    const out = moveTo(LIST, 0, 2);
    expect(out).not.toBe(LIST);
    expect(moveUp(LIST, 0)).not.toBe(LIST);
    expect(LIST).toEqual(['a', 'b', 'c', 'd']);
  });
});
