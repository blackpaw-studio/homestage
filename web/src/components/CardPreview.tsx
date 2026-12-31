// The card editor's preview aside: the saved
// card as the director draws it, refreshed after a save, every 10 s and on demand. While the form
// has unsaved edits it keeps showing the saved card and says "Save to update the preview". An event
// or briefing card has no history, so it offers no replay.
import { useEffect, useRef, useState } from 'preact/hooks';
import type { Api, Card, CardLayout } from '../api';
import { previewReadout } from '../cardText';
import { Icon } from './ui';
import { ReplayPane } from './ReplayPane';

export const PREVIEW_REFRESH_MS = 10_000;

export interface CardPreviewProps {
  readonly api: Api;
  /** The saved source's id; null until the card is first saved. */
  readonly sourceId: string | null;
  /** The saved card, for the readout. */
  readonly card: Card | null;
  /** The layout in the form, for what to say before the first save. */
  readonly layout: CardLayout | undefined;
  readonly dirty: boolean;
  /** Changes on every save, so the preview redraws at once. */
  readonly version: number;
  readonly tz: string;
  readonly mapKeyMissing: boolean;
  readonly outputSize: string;
}

/** Cards the director draws from its own data, so there is no history to replay. */
const directorDrawn = (layout: CardLayout | undefined): boolean => layout === 'event' || layout === 'briefing';

type Shot = { readonly url: string; readonly at: Date } | null;

/** The saved source's frame from the director, refreshed after a save, every 10 s and on demand. */
export function useSnapshot(api: Api, sourceId: string | null, version: number, enabled: boolean) {
  const [shot, setShot] = useState<Shot>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const current = useRef<string | null>(null);

  useEffect(() => {
    if (!sourceId || !enabled) return;
    const ctl = new AbortController();
    api.snapshot(sourceId, ctl.signal).then(
      (snap) => {
        const url = URL.createObjectURL(snap.blob);
        if (current.current) URL.revokeObjectURL(current.current);
        current.current = url;
        setShot({ url, at: new Date() });
        setProblem(null);
      },
      (e: unknown) => !ctl.signal.aborted && setProblem(e instanceof Error ? e.message : 'The preview didn’t load.'),
    );
    return () => ctl.abort();
  }, [api, sourceId, version, tick, enabled]);

  useEffect(() => {
    if (!sourceId || !enabled) return;
    const timer = setInterval(() => setTick((t) => t + 1), PREVIEW_REFRESH_MS);
    return () => clearInterval(timer);
  }, [sourceId, enabled]);

  useEffect(() => () => {
    if (current.current) URL.revokeObjectURL(current.current);
  }, []);

  return { shot, problem, refresh: () => setTick((t) => t + 1) };
}

export function CardPreview({ api, sourceId, card, layout, dirty, version, tz, mapKeyMissing, outputSize }: CardPreviewProps) {
  const [picked, setMode] = useState<'live' | 'replay'>('live');
  const replayable = !directorDrawn(card?.layout);
  const mode = replayable ? picked : 'live';
  const { shot, problem, refresh } = useSnapshot(api, sourceId, version, mode === 'live');
  if (!sourceId || !card) {
    return (
      <section class="card surface card-preview" aria-live="polite" aria-label="Preview">
        <div class="card-preview__empty">{Icon.photoPlain()}<b>No preview yet</b><p>Save the card and the director draws it here.</p></div>
        <div class="card-preview__head"><b>On the HomeView</b></div>
        <p class="card-preview__meta">{outputSize} · {directorDrawn(layout) ? 'drawn by the director' : 'drawn from Home Assistant'}</p>
      </section>
    );
  }
  const meta = dirty
    ? <><b>Save to update the preview.</b> This is the saved card.</>
    : problem ? <span class="meta--error">{problem}</span>
      : shot ? previewReadout(card, { at: shot.at, tz, mapKeyMissing }) : 'Drawing the card…';
  const replaying = mode === 'replay';
  return (
    <section class="card surface card-preview" aria-live="polite" aria-label="Preview">
      {replaying ? null : shot
        ? <img class="card-preview__img" src={shot.url} alt={`Preview of the saved card: ${card.title}`} width={1088} height={1088} />
        : <div class="card-preview__empty skeleton" aria-hidden="true" />}
      <div class="card-preview__head">
        <b>On the HomeView</b>
        {replayable ? <span class="seg seg--sm" role="radiogroup" aria-label="Preview mode">
          {(['live', 'replay'] as const).map((m) => (
            <label key={m}>
              <input type="radio" name="preview-mode" checked={mode === m} onChange={() => setMode(m)} />
              <span>{m === 'live' ? 'Live' : 'Replay'}</span>
            </label>
          ))}
        </span> : null}
        {replaying ? null : <button class="icon-btn" type="button" aria-label="Refresh preview" onClick={refresh}>{Icon.refresh()}</button>}
      </div>
      {replaying
        ? <ReplayPane key={sourceId} api={api} sourceId={sourceId} card={card} tz={tz} version={version} />
        : <p class="card-preview__meta">{meta}</p>}
    </section>
  );
}
