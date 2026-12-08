// The card preview's Replay mode: pick a moment the card would have shown (or any time, when none
// is recorded), scrub through it and step between recorded changes. State lives in replayModel.ts.
import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import type { Api, Card } from '../api';
import { momentLabel } from '../cardText';
import { fmtDay, fmtTime, toZonedLocal } from '../format';
import { createReplay, type Replay, type ReplayState } from '../replayModel';
import { Icon } from './ui';

export interface ReplayPaneProps {
  readonly api: Api;
  /** The saved card's source id. */
  readonly sourceId: string;
  readonly card: Card;
  readonly tz: string;
  /** Changes on every save of the card, so the frame on screen is drawn again from the saved card. */
  readonly version: number;
}

const browserTimers = {
  set: (fn: () => void, ms: number) => setTimeout(fn, ms),
  clear: (handle: unknown) => clearTimeout(handle as ReturnType<typeof setTimeout>),
};

function useReplay(api: Api, sourceId: string, tz: string): readonly [Replay, ReplayState] {
  const [state, setState] = useState<ReplayState | null>(null);
  const replay = useMemo(
    () => createReplay({ api, sourceId, timers: browserTimers, now: () => new Date(), tz }, setState),
    [api, sourceId, tz],
  );
  useEffect(() => {
    void replay.load();
    return () => replay.dispose();
  }, [replay]);
  return [replay, state ?? replay.state()];
}

function useFrameUrl(frame: Blob | null): string | null {
  const url = useMemo(() => (frame ? URL.createObjectURL(frame) : null), [frame]);
  useEffect(() => () => { if (url) URL.revokeObjectURL(url); }, [url]);
  return url;
}

const seconds = (d: Date) => Math.floor(d.getTime() / 1000);

export function ReplayPane({ api, sourceId, card, tz, version }: ReplayPaneProps) {
  const [replay, state] = useReplay(api, sourceId, tz);
  const shownVersion = useRef(version);
  useEffect(() => {
    if (shownVersion.current === version) return;
    shownVersion.current = version;
    replay.refresh();
  }, [replay, version]);
  const url = useFrameUrl(state.frame);
  const { min, max } = replay.range();
  const picker = replay.pickerBounds();
  const at = state.t?.toISOString() ?? null;
  const readout = at ? `${fmtDay(at, tz)}, ${fmtTime(at, tz)}` : null;

  const meta = state.error
    ? <span class="meta--error">{state.error}</span>
    : !state.loaded ? 'Reading Home Assistant’s history…'
      : state.busy ? 'Drawing the frame…'
        : 'From Home Assistant’s history. Photos aren’t recorded, so the photo slot is a placeholder.';

  return (
    <>
      {url
        ? <img class="card-preview__img" src={url} alt={`Replay of the saved card${readout ? ` at ${readout}` : ''}: ${card.title}`} width={1088} height={1088} />
        : <div class="card-preview__empty skeleton" aria-hidden="true" />}
      <p class="card-preview__meta replay__meta">{meta}</p>
      <div class="replay">
        {state.loaded && state.mode === 'moments' ? (
          <select class="select replay__moment" aria-label="Moment" value={String(state.selected ?? 0)}
            onChange={(e) => replay.select(Number(e.currentTarget.value))}>
            {state.moments.map((m, i) => <option key={`${m.rule_id}-${m.start}`} value={String(i)}>{momentLabel(m, tz)}</option>)}
          </select>
        ) : null}
        {state.loaded && state.mode === 'picker' ? (
          <div class="replay__picker">
            <p class="replay__empty"><b>No past activations found.</b> Pick a time to preview.</p>
            <input class="select replay__time" type="datetime-local" aria-label="Time to preview"
              min={toZonedLocal(picker.min, tz)} max={toZonedLocal(picker.max, tz)}
              value={state.t ? toZonedLocal(state.t, tz) : ''}
              onChange={(e) => replay.pick(e.currentTarget.value)} />
          </div>
        ) : null}
        {state.loaded ? (
          <div class="replay__scrub">
            <button class="icon-btn" type="button" aria-label="Previous change" disabled={!state.t}
              onClick={() => void replay.step(-1)}>{Icon.back()}</button>
            {state.mode === 'moments' ? (
              <input class="replay__slider" type="range" aria-label="Time in the replay"
                min={seconds(min)} max={seconds(max)} step={1} value={state.t ? seconds(state.t) : seconds(min)}
                aria-valuetext={readout ?? undefined}
                onInput={(e) => replay.scrub(new Date(Number(e.currentTarget.value) * 1000))} />
            ) : <span class="replay__readout replay__readout--grow">{readout ?? 'No time chosen'}</span>}
            <button class="icon-btn" type="button" aria-label="Next change" disabled={!state.t}
              onClick={() => void replay.step(1)}>{Icon.chevron()}</button>
          </div>
        ) : null}
        {state.loaded && state.mode === 'moments' ? <p class="replay__readout" aria-live="off">{readout}</p> : null}
      </div>
    </>
  );
}
