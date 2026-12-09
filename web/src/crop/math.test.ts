import { describe, expect, it } from 'vitest';
import {
  MIN_CROP,
  clampSquare,
  dragMove,
  dragResize,
  fullHeight,
  growCentered,
  validateCrop,
  previewToSource,
  snapEven,
  sourceToPreview,
  type Corner,
  type Frame,
  type Square,
} from './math';

const FRAME: Frame = { w: 1920, h: 1080 };
const CORNERS: Corner[] = ['nw', 'ne', 'sw', 'se'];
const DELTAS = [-5000, -300, -7, -1, 0, 1, 7, 300, 5000];

const isEven = (n: number) => Number.isInteger(n) && n % 2 === 0;
const inside = (s: Square, f: Frame) =>
  s.x >= 0 && s.y >= 0 && s.x + s.size <= f.w && s.y + s.size <= f.h;
const valid = (s: Square, f: Frame) =>
  inside(s, f) && s.size >= MIN_CROP && [s.x, s.y, s.size].every(isEven);

describe('snapEven', () => {
  it('floors to an even integer so a value never grows past its bound', () => {
    expect(snapEven(7)).toBe(6);
    expect(snapEven(8.9)).toBe(8);
    expect(snapEven(0)).toBe(0);
  });
});

describe('clampSquare', () => {
  it('pulls an oversized or out-of-frame square back inside, even-aligned', () => {
    const s = clampSquare({ x: -40, y: 1075, size: 5000 }, FRAME);
    expect(valid(s, FRAME)).toBe(true);
    expect(s.size).toBe(1080);
  });

  it('enforces the minimum size', () => {
    expect(clampSquare({ x: 10, y: 10, size: 2 }, FRAME).size).toBe(MIN_CROP);
  });

  it('works on odd-sized frames', () => {
    const odd: Frame = { w: 1281, h: 721 };
    expect(valid(clampSquare({ x: 9999, y: 9999, size: 9999 }, odd), odd)).toBe(true);
  });
});

describe('dragMove', () => {
  it('keeps size and stays valid for every delta, including past every edge', () => {
    const start: Square = { x: 400, y: 200, size: 500 };
    for (const dx of DELTAS) {
      for (const dy of DELTAS) {
        const s = dragMove(start, dx, dy, FRAME);
        expect(s.size).toBe(500);
        expect(valid(s, FRAME)).toBe(true);
      }
    }
  });

  it('moves freely when there is room', () => {
    expect(dragMove({ x: 400, y: 200, size: 500 }, 10, -20, FRAME)).toEqual({ x: 410, y: 180, size: 500 });
  });
});

describe('dragResize', () => {
  it('stays valid at every corner for every delta', () => {
    const start: Square = { x: 400, y: 200, size: 500 };
    for (const corner of CORNERS) {
      for (const dx of DELTAS) {
        for (const dy of DELTAS) {
          expect(valid(dragResize(start, corner, dx, dy, FRAME), FRAME)).toBe(true);
        }
      }
    }
  });

  it('keeps the opposite corner fixed', () => {
    const start: Square = { x: 400, y: 200, size: 500 };
    const se = dragResize(start, 'se', 50, 50, FRAME);
    expect([se.x, se.y, se.size]).toEqual([400, 200, 550]);
    const nw = dragResize(start, 'nw', -50, -50, FRAME);
    expect([nw.x + nw.size, nw.y + nw.size]).toEqual([900, 700]);
    expect(nw.size).toBe(550);
  });

  it('shrinks no further than the minimum', () => {
    const s = dragResize({ x: 400, y: 200, size: 500 }, 'se', -5000, -5000, FRAME);
    expect(s.size).toBe(MIN_CROP);
  });

  it('grows to the frame edge when dragged past it, from a corner square', () => {
    const s = dragResize({ x: 0, y: 0, size: 100 }, 'se', 5000, 5000, FRAME);
    expect(s).toEqual({ x: 0, y: 0, size: 1080 });
  });
});

describe('preview <-> source mapping', () => {
  it('round-trips even source squares across scales', () => {
    const src: Square = { x: 120, y: 64, size: 400 };
    for (const scale of [0.25, 1 / 3, 0.5, 0.75, 1, 1.5]) {
      expect(previewToSource(sourceToPreview(src, scale), scale)).toEqual(src);
    }
  });

  it('produces even integers that fit the frame from arbitrary preview pixels', () => {
    const s = previewToSource({ x: 333.3, y: 17.9, size: 211.7 }, 0.37);
    expect(valid(clampSquare(s, FRAME), FRAME)).toBe(true);
    expect([s.x, s.y, s.size].every(isEven)).toBe(true);
  });
});

describe('fullHeight', () => {
  it('is the largest even square, centred and valid', () => {
    const s = fullHeight(FRAME);
    expect(s).toEqual({ x: 420, y: 0, size: 1080 });
    const portrait: Frame = { w: 721, h: 1281 };
    expect(valid(fullHeight(portrait), portrait)).toBe(true);
  });
});

describe('growCentered', () => {
  it('resizes around the centre and stays valid at every edge', () => {
    const grown = growCentered({ x: 400, y: 200, size: 500 }, 100, FRAME);
    expect(grown).toEqual({ x: 350, y: 150, size: 600 });
    for (const d of DELTAS) {
      for (const at of [{ x: 0, y: 0 }, { x: 1420, y: 580 }]) {
        expect(valid(growCentered({ ...at, size: 500 }, d, FRAME), FRAME)).toBe(true);
      }
    }
  });
});

describe('validateCrop', () => {
  it('names the rule that is broken', () => {
    expect(validateCrop({ x: 0, y: 0, size: 500 }, null)).toMatch(/frame size/i);
    expect(validateCrop({ x: 0, y: 0, size: MIN_CROP - 2 }, FRAME)).toMatch(/at least/i);
    expect(validateCrop({ x: 1, y: 0, size: 500 }, FRAME)).toMatch(/even/i);
    expect(validateCrop({ x: 0.5, y: 0, size: 500 }, FRAME)).toMatch(/whole/i);
    expect(validateCrop({ x: -2, y: 0, size: 500 }, FRAME)).toMatch(/inside/i);
    expect(validateCrop({ x: 1500, y: 0, size: 500 }, FRAME)).toMatch(/fit/i);
  });

  it('accepts a good crop', () => {
    expect(validateCrop({ x: 420, y: 0, size: 1080 }, FRAME)).toBeNull();
  });
});

describe('minimum size', () => {
  it('is large enough that the 1088 px output is not mostly upscale blur', () => {
    expect(MIN_CROP).toBe(360);
  });
});

describe('pictures smaller than the minimum crop', () => {
  const small = { w: 320, h: 241 };

  it('fullHeight is the largest even square that fits, never negative and savable', () => {
    const s = fullHeight(small);
    expect(s).toEqual({ x: 40, y: 0, size: 240 });
    expect(validateCrop(s, small)).toBeNull();
  });

  it('every clamp and drag stays inside the picture', () => {
    for (const s of [
      clampSquare({ x: 0, y: 0, size: 2 }, small),
      clampSquare({ x: -40, y: -120, size: 360 }, small),
      growCentered(fullHeight(small), 100, small),
      growCentered(fullHeight(small), -500, small),
      dragResize({ x: 40, y: 0, size: 240 }, 'se', 500, 500, small),
      dragResize({ x: 40, y: 0, size: 240 }, 'nw', 500, 500, small),
    ]) {
      expect(inside(s, small)).toBe(true);
      expect([s.x, s.y, s.size].every(isEven)).toBe(true);
      expect(validateCrop(s, small)).toBeNull();
    }
  });

  it('a picture at or above the minimum still floors at MIN_CROP', () => {
    expect(clampSquare({ x: 0, y: 0, size: 2 }, { w: 360, h: 400 }).size).toBe(MIN_CROP);
  });
});
