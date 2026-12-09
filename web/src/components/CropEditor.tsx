// The v2 crop layout, as a controlled part of the source editor: frame with the square, preview,
// X / Y / Size, Full height and Reset crop. The page owns the draft and the save.
import type { ComponentChildren } from 'preact';
import { useEffect, useRef, useState } from 'preact/hooks';
import type { Size } from '../api';
import { clampSquare, dragMove, dragResize, fullHeight, growCentered, type Corner, type Square } from '../crop/math';
import { fmtTime } from '../format';
import type { FrameState } from '../frames';
import { SNAPSHOT_FRESH_MS } from '../hooks';
import { Button, CropImage, Icon } from './ui';

const STEP = 8;
const BIG_STEP = 80;
export const DEFAULT_OUTPUT = 1088;

interface Drag {
  readonly corner: Corner | null;
  readonly start: Square;
  readonly sx: number;
  readonly sy: number;
}

export interface CropEditorProps {
  readonly frame: FrameState;
  /** The frame size to edit against: the grabbed frame's, else the last known one. */
  readonly size: Size | null;
  readonly crop: Square;
  readonly output: Size | null;
  readonly tz: string;
  readonly now: Date;
  readonly canReset: boolean;
  readonly invalid: boolean;
  /** Shown in place of the frame when there is nothing to crop yet (a new source, a bad URL). */
  readonly empty: { readonly title: string; readonly body: ComponentChildren; readonly meta: ComponentChildren } | null;
  readonly onChange: (crop: Square) => void;
  readonly onReset: () => void;
  readonly onGrab: () => void;
  /** What to try when grabbing fails; the default is about a stream URL. */
  readonly failedHint?: string;
}

export function CropEditor({ frame, size, crop, output, tz, now, canReset, invalid, empty, onChange, onReset, onGrab, failedHint = 'Check the stream URL above, then try again.' }: CropEditorProps) {
  const frameRef = useRef<HTMLDivElement>(null);
  const sqRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<Drag | null>(null);
  const [width, setWidth] = useState(0);
  const ready = frame.phase === 'ready' && !empty;
  const loading = frame.phase === 'loading' && !empty;
  const failed = frame.phase === 'failed' && !empty;

  useEffect(() => {
    const el = frameRef.current;
    if (!el) return;
    setWidth(el.clientWidth);
    const observer = new ResizeObserver(() => setWidth(el.clientWidth));
    observer.observe(el);
    return () => observer.disconnect();
  }, [ready]);

  const fit = (next: Square) => onChange(size ? clampSquare(next, size) : next);
  const k = size && width > 0 ? width / size.w : 0;
  const box = size && k
    ? { left: `${crop.x * k}px`, top: `${crop.y * k}px`, width: `${crop.size * k}px`, height: `${crop.size * k}px` }
    : undefined;

  // Pointer: drag the body to move; drag a corner to resize with the opposite corner fixed.
  const onPointerDown = (e: PointerEvent) => {
    const target = e.target as HTMLElement;
    const corner = (target.closest('.handle') as HTMLElement | null)?.dataset.h as Corner | undefined;
    if (!corner && !target.closest('.sq')) return;
    e.preventDefault();
    frameRef.current?.setPointerCapture(e.pointerId);
    dragRef.current = { corner: corner ?? null, start: crop, sx: e.clientX, sy: e.clientY };
    sqRef.current?.focus({ preventScroll: true });
  };
  const onPointerMove = (e: PointerEvent) => {
    const drag = dragRef.current;
    if (!drag || !size || !k) return;
    const dx = (e.clientX - drag.sx) / k;
    const dy = (e.clientY - drag.sy) / k;
    onChange(drag.corner ? dragResize(drag.start, drag.corner, dx, dy, size) : dragMove(drag.start, dx, dy, size));
  };
  const endDrag = () => {
    dragRef.current = null;
  };
  const onKeyDown = (e: KeyboardEvent) => {
    const dir = ({ ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] } as Record<string, [number, number]>)[e.key];
    if (!dir || !size) return;
    e.preventDefault();
    const step = e.shiftKey ? BIG_STEP : STEP;
    onChange(e.altKey ? growCentered(crop, (dir[0] || -dir[1]) * step, size) : dragMove(crop, dir[0] * step, dir[1] * step, size));
  };
  const commitField = (key: keyof Square) => (e: Event) => {
    const value = Number((e.currentTarget as HTMLInputElement).value);
    if (Number.isFinite(value)) fit({ ...crop, [key]: value });
  };

  const fresh = frame.phase === 'ready' && now.getTime() - frame.takenAt.getTime() < SNAPSHOT_FRESH_MS;
  const outW = output?.w ?? DEFAULT_OUTPUT;
  const outH = output?.h ?? DEFAULT_OUTPUT;
  const fieldsOff = !ready && !(failed && size);

  return (
    <div class="crop">
      <section class="card surface crop__main" aria-label="Source frame">
        {empty ? (
          <div class="frame-empty">{Icon.photoPlain()}<h2>{empty.title}</h2><p>{empty.body}</p></div>
        ) : (
          <div
            class={`frame${loading ? ' skeleton' : ''}${failed ? ' frame--failed' : ''}`}
            ref={frameRef}
            style={ready && frame.phase === 'ready' ? { backgroundImage: `url(${frame.url})` } : undefined}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={endDrag}
            onPointerCancel={endDrag}
          >
            {ready && box ? (
              <>
                <div class="frame__clip"><div class="shade" style={box} /></div>
                <div class="sq" ref={sqRef} style={box} tabIndex={0} role="group"
                  aria-label="Crop square. Arrow keys move it, Shift moves further, Alt with arrows resizes." onKeyDown={onKeyDown}>
                  <span class="handle" data-h="nw" /><span class="handle" data-h="ne" />
                  <span class="handle" data-h="sw" /><span class="handle" data-h="se" />
                  <span class="sq__dims">{crop.size} × {crop.size}</span>
                </div>
              </>
            ) : null}
            {loading ? (
              <div class="frame-state" role="status"><p>Grabbing a frame from the source. This can take up to 15 seconds.</p></div>
            ) : null}
            {frame.phase === 'failed' ? (
              <div class="frame-state" role="alert">
                {Icon.photo()}
                <h2>Couldn’t grab a frame</h2>
                <p>
                  {frame.timedOut ? 'The source didn’t answer within 15 seconds.' : frame.message} {failedHint}
                  {size ? ` You can still type a crop; it’s checked against the last known frame size, ${size.w} × ${size.h}.` : ''}
                </p>
                <Button small primary icon="refresh" label="Try again" onClick={onGrab} />
              </div>
            ) : null}
          </div>
        )}
        <div class="frame-meta">
          <span>
            {empty ? empty.meta : null}
            {ready && frame.phase === 'ready' ? `Frame from ${fmtTime(frame.takenAt.toISOString(), tz)} · ${frame.size.w} × ${frame.size.h}` : null}
            {loading ? 'Grabbing frame…' : null}
            {frame.phase === 'failed' && !empty ? <span class="meta--error">Last attempt failed at {fmtTime(frame.failedAt.toISOString(), tz)}</span> : null}
          </span>
          {empty || failed ? null : <Button small icon="refresh" label="Grab new frame" busy={loading} disabled={fresh} onClick={onGrab} />}
        </div>
      </section>

      <div class="crop__side">
        <section class="card surface" aria-labelledby="pv-title">
          {ready && frame.phase === 'ready' ? (
            <CropImage class="preview" role="img" aria-label="What the HomeView will show" url={frame.url} frame={frame.size} crop={crop} />
          ) : (
            <div class={`preview ${loading ? 'skeleton' : 'preview--empty'}`} role="img" aria-label="What the HomeView will show">
              {loading ? null : 'No frame yet'}
            </div>
          )}
          <div class="preview-caption"><b id="pv-title">On the HomeView</b><span>{outW} × {outH}</span></div>
        </section>
        <div style={{ display: 'grid', gap: 'var(--s-3)' }}>
          <ul class="list surface" aria-label="Position in source pixels">
            {(['x', 'y', 'size'] as const).map((key) => (
              <li key={key}>
                <label class="k" for={`c-${key}`}>{key === 'size' ? 'Size' : key.toUpperCase()}</label>
                <span>
                  <input id={`c-${key}`} type="number" inputMode="numeric" step={1} value={crop[key]} disabled={fieldsOff}
                    aria-invalid={invalid || undefined} onChange={commitField(key)} />
                  <span class="unit">px</span>
                </span>
              </li>
            ))}
          </ul>
          <p class="hint">{!fieldsOff && crop.size < outW ? `Below ${outW} px the picture is upscaled and looks softer.` : 'Always square and inside the frame.'}</p>
          <div class="btn-row">
            <Button small label="Full height" disabled={fieldsOff || !size} onClick={() => size && onChange(fullHeight(size))} />
            <Button small label="Reset crop" disabled={!canReset} onClick={onReset} />
          </div>
        </div>
      </div>
    </div>
  );
}
