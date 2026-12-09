// One frame per source, grabbed on first use and shared by every thumbnail, hero and editor.
import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import { ApiError, type Api, type Size, type Snapshot } from './api';

export type FrameState =
  | { readonly phase: 'idle' }
  | { readonly phase: 'loading'; readonly lastSize: Size | null }
  | { readonly phase: 'ready'; readonly url: string; readonly size: Size; readonly takenAt: Date }
  | { readonly phase: 'failed'; readonly message: string; readonly timedOut: boolean; readonly failedAt: Date; readonly lastSize: Size | null };

export interface Frames {
  readonly get: (sourceId: string) => FrameState;
  /** Grab once if this source has no frame yet. */
  readonly ensure: (sourceId: string) => void;
  /** Grab a fresh frame now. */
  readonly grab: (sourceId: string) => Promise<void>;
  /** Forget a source's frame (its URL changed or it was deleted). */
  readonly drop: (sourceId: string) => void;
}

const IDLE: FrameState = { phase: 'idle' };
const sizeOf = (f: FrameState | undefined): Size | null =>
  !f ? null : f.phase === 'ready' ? f.size : f.phase === 'loading' || f.phase === 'failed' ? f.lastSize : null;

/** One frame per source id, grabbed with the Api's source snapshot. */
export const useFrames = (api: Api): Frames => useFramesWith(api, (id) => api.snapshot(id));

/** One picture per image.* or camera.* entity id, for choosing a card's crop. */
export const usePictures = (api: Api): Frames => useFramesWith(api, (id) => api.pictureSnapshot(id));

function useFramesWith(api: Api, load: (id: string) => Promise<Snapshot>): Frames {
  const [frames, setFrames] = useState<Readonly<Record<string, FrameState>>>({});
  const live = useRef<Record<string, FrameState>>({});
  const urls = useRef<Record<string, string>>({});

  const put = useCallback((id: string, next: FrameState) => {
    live.current = { ...live.current, [id]: next };
    setFrames(live.current);
  }, []);

  const grab = useCallback(async (id: string) => {
    put(id, { phase: 'loading', lastSize: sizeOf(live.current[id]) });
    try {
      const snap = await load(id);
      const url = URL.createObjectURL(snap.blob);
      const old = urls.current[id];
      if (old) URL.revokeObjectURL(old);
      urls.current[id] = url;
      put(id, { phase: 'ready', url, size: { w: snap.sourceWidth, h: snap.sourceHeight }, takenAt: new Date() });
    } catch (e) {
      put(id, {
        phase: 'failed',
        message: e instanceof Error ? e.message : String(e),
        timedOut: e instanceof ApiError && e.status === 504,
        failedAt: new Date(),
        lastSize: sizeOf(live.current[id]),
      });
    }
  }, [api, put]); // `load` always closes over `api`, so it changes only with it

  const ensure = useCallback((id: string) => {
    if ((live.current[id] ?? IDLE).phase === 'idle') void grab(id);
  }, [grab]);

  const drop = useCallback((id: string) => {
    const old = urls.current[id];
    if (old) URL.revokeObjectURL(old);
    delete urls.current[id];
    const { [id]: _gone, ...rest } = live.current;
    live.current = rest;
    setFrames(rest);
  }, []);

  useEffect(() => () => Object.values(urls.current).forEach((u) => URL.revokeObjectURL(u)), []);

  const get = useCallback((id: string) => frames[id] ?? IDLE, [frames]);
  return { get, ensure, grab, drop };
}
