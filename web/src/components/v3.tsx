// v3 building blocks: route line, trigger tile, source thumbnail, page heads.
import type { ComponentChildren } from 'preact';
import { useEffect } from 'preact/hooks';
import type { CropSquare, Source, TriggerType } from '../api';
import { fullHeight } from '../crop/math';
import type { RouteView } from '../dashboardModel';
import type { Frames } from '../frames';
import { CropImage, Icon } from './ui';

type IconName = keyof typeof Icon;
const TRIGGER_ICON: Readonly<Record<TriggerType | 'manual', IconName>> = {
  sun: 'sun', schedule: 'calendar', ha_state: 'sensor', now_playing: 'nowPlaying', weather: 'cloudRain', sports: 'ball', ha_event: 'doorbell', manual: 'hand',
};

export function RouteLine({ route, quiet = false }: { readonly route: RouteView; readonly quiet?: boolean }) {
  return (
    <span class={`route${quiet ? ' route--quiet' : ''}`}>
      {route.trigger ? <span class="route__icon">{Icon[TRIGGER_ICON[route.trigger]]()}</span> : null}
      <span class="route__lead">{route.lead}</span>
      <span class="route__arrow">{Icon.arrow()}</span>
      <span class="route__to">{route.source}</span>
    </span>
  );
}

export function Tile({ trigger, variant = '' }: { readonly trigger: TriggerType | 'manual'; readonly variant?: '' | 'live' | 'off' }) {
  return <span class={`tile${variant ? ` tile--${variant}` : ''}`}>{Icon[TRIGGER_ICON[trigger]]()}</span>;
}

export interface ThumbProps {
  readonly source: Source;
  readonly frames: Frames;
  readonly class?: string;
  readonly label?: string;
}

/** A source painted at its saved crop (or a centred full-height square when it has none). */
export function Thumb({ source, frames, class: cls = 'thumb', label }: ThumbProps) {
  const id = source.id;
  useEffect(() => {
    if (id) frames.ensure(id);
  }, [id, frames]);
  const frame = id ? frames.get(id) : null;
  const aria = label ? { role: 'img' as const, 'aria-label': label } : { 'aria-hidden': true };
  if (!frame || frame.phase !== 'ready') return <span class={`${cls}${frame?.phase === 'loading' ? ' skeleton' : ''}`} {...aria} />;
  const crop: CropSquare = (source.kind === 'stream' ? source.crop : null) ?? fullHeight(frame.size);
  return <CropImage class={cls} url={frame.url} frame={frame.size} crop={crop} {...aria} />;
}

export function BackLink({ href, label }: { readonly href: string; readonly label: string }) {
  return <a class="back" href={href}>{Icon.back()}{label}</a>;
}

export function ListHead({ title, sub, action }: { readonly title: string; readonly sub: string; readonly action: ComponentChildren }) {
  return (
    <div class="page-head page-head--action">
      <div>
        <h1>{title}</h1>
        <p>{sub}</p>
      </div>
      {action}
    </div>
  );
}

/** Opens the setup gallery sheet. Marked so the sheet can return focus here after a page remounts behind it. */
export function GalleryButton({ onOpen, primary = false }: { readonly onOpen: () => void; readonly primary?: boolean }) {
  return (
    <button class={`btn${primary ? ' btn--primary' : ''}`} type="button" data-gallery-opener onClick={onOpen}>
      {Icon.plus()}Add from gallery
    </button>
  );
}
