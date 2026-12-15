/** Where Tab or Shift+Tab lands inside a focus trap of `count` focusable elements, given the one now focused
 * (`current`, -1 when focus is outside the list). Wraps at both ends; -1 when there is nothing to focus. */
export function nextFocusIndex(count: number, current: number, shift: boolean): number {
  if (count <= 0) return -1;
  if (current < 0 || current >= count) return shift ? count - 1 : 0;
  return (current + (shift ? -1 : 1) + count) % count;
}
