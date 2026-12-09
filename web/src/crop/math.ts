export interface Frame {
  readonly w: number;
  readonly h: number;
}

export interface Square {
  readonly x: number;
  readonly y: number;
  readonly size: number;
}

export type Corner = 'nw' | 'ne' | 'sw' | 'se';

/** Smallest crop edge in source pixels (even, so 4:2:0 stays aligned). Below this the 1088 px output is mostly upscale blur. */
export const MIN_CROP = 360;

const clamp = (n: number, lo: number, hi: number) => Math.min(Math.max(n, lo), hi);

/** Floor to an even integer: a snapped value never exceeds the bound it was clamped to. */
export const snapEven = (n: number): number => Math.floor(n / 2) * 2;

/** Largest legal crop edge for the frame: its shortest side, even. */
const maxSize = (frame: Frame): number => snapEven(Math.min(frame.w, frame.h));

/** Smallest legal crop edge: MIN_CROP, or the whole picture when that is smaller. */
const minSize = (frame: Frame): number => Math.min(MIN_CROP, maxSize(frame));

export function clampSquare(sq: Square, frame: Frame): Square {
  const size = clamp(snapEven(sq.size), minSize(frame), maxSize(frame));
  return {
    size,
    x: clamp(snapEven(sq.x), 0, snapEven(frame.w - size)),
    y: clamp(snapEven(sq.y), 0, snapEven(frame.h - size)),
  };
}

export const dragMove = (sq: Square, dx: number, dy: number, frame: Frame): Square =>
  clampSquare({ ...sq, x: sq.x + dx, y: sq.y + dy }, frame);

/** Resize from a corner, keeping the opposite corner fixed and the square square. */
export function dragResize(sq: Square, corner: Corner, dx: number, dy: number, frame: Frame): Square {
  const west = corner === 'nw' || corner === 'sw';
  const north = corner === 'nw' || corner === 'ne';
  // Measured in the handle's own direction: crossing the anchor shrinks to the minimum, never flips.
  const grow = Math.max(west ? -dx : dx, north ? -dy : dy);
  const anchorX = west ? sq.x + sq.size : sq.x;
  const anchorY = north ? sq.y + sq.size : sq.y;
  const room = Math.min(west ? anchorX : frame.w - anchorX, north ? anchorY : frame.h - anchorY);
  const size = clamp(snapEven(sq.size + grow), minSize(frame), Math.max(minSize(frame), Math.min(snapEven(room), maxSize(frame))));
  return clampSquare(
    { size, x: west ? anchorX - size : anchorX, y: north ? anchorY - size : anchorY },
    frame,
  );
}

/** `scale` is previewWidth / sourceWidth. */
export const sourceToPreview = (sq: Square, scale: number): Square => ({
  x: sq.x * scale,
  y: sq.y * scale,
  size: sq.size * scale,
});

export const previewToSource = (sq: Square, scale: number): Square => ({
  x: snapEven(Math.round(sq.x / scale)),
  y: snapEven(Math.round(sq.y / scale)),
  size: snapEven(Math.round(sq.size / scale)),
});

/** Grow or shrink around the centre (keyboard: Alt + arrows). */
export function growCentered(sq: Square, delta: number, frame: Frame): Square {
  const size = clamp(snapEven(sq.size + delta), minSize(frame), maxSize(frame));
  const half = (size - sq.size) / 2;
  return clampSquare({ size, x: sq.x - half, y: sq.y - half }, frame);
}

/** Largest square, centred ("Full height"). */
export function fullHeight(frame: Frame): Square {
  const size = maxSize(frame);
  return clampSquare({ size, x: (frame.w - size) / 2, y: (frame.h - size) / 2 }, frame);
}

/** Why a crop can't be saved, or null. Mirrors the server's rules. */
export function validateCrop(sq: Square, frame: Frame | null): string | null {
  if (!frame) return 'The source frame size isn’t known yet. Grab a frame first.';
  if (![sq.x, sq.y, sq.size].every(Number.isInteger)) return 'Use whole pixels.';
  if (sq.size < minSize(frame)) return `Size must be at least ${minSize(frame)} px.`;
  if (![sq.x, sq.y, sq.size].every((n) => n % 2 === 0)) return 'Use even numbers so the picture stays aligned.';
  if (sq.x < 0 || sq.y < 0) return 'The square must start inside the frame.';
  if (sq.x + sq.size > frame.w || sq.y + sq.size > frame.h) {
    return `The square must fit inside the ${frame.w} × ${frame.h} frame.`;
  }
  return null;
}

/** The crop's own fields, keyed `<prefix>.x|y|size`: 4:2:0 chroma needs even offsets and an even, positive side. */
export function cropFieldErrors(crop: Square, prefix: string): Record<string, string> {
  const errors: Record<string, string> = {};
  for (const key of ['x', 'y'] as const) {
    const v = crop[key];
    if (!Number.isInteger(v) || v < 0) errors[`${prefix}.${key}`] = 'Must be a whole number, not negative.';
    else if (v % 2) errors[`${prefix}.${key}`] = 'Must be even.';
  }
  if (!Number.isInteger(crop.size) || crop.size <= 0) errors[`${prefix}.size`] = 'Must be a positive whole number.';
  else if (crop.size % 2) errors[`${prefix}.size`] = 'Must be even.';
  return errors;
}
