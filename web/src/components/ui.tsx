import type { ComponentChildren, JSX } from 'preact';
import type { PillTone } from '../dashboardModel';
import { useElementWidth } from '../hooks';
import type { Size } from '../api';
import type { Square } from '../crop/math';

const svg = { fill: 'none', stroke: 'currentColor', 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': true } as const;

export const Icon = {
  info: () => (<svg viewBox="0 0 22 22" {...svg} stroke-width="1.6"><circle cx="11" cy="11" r="9" /><path d="M11 10v5.5M11 6.8v.1" /></svg>),
  alert: () => (<svg viewBox="0 0 22 22" {...svg} stroke-width="1.6"><circle cx="11" cy="11" r="9" /><path d="M11 6.5v5.5M11 15.3v.1" /></svg>),
  check: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.7"><path d="m3.5 8.5 3 3 6-7" /></svg>),
  chevron: () => (<svg viewBox="0 0 8 13" {...svg} stroke-width="1.8"><path d="m1.5 1.5 5 5-5 5" /></svg>),
  photo: () => (<svg class="big" viewBox="0 0 30 30" {...svg} stroke-width="1.6"><rect x="3.5" y="6.5" width="23" height="17" rx="4" /><path d="m3.5 19.5 6-5 5 4 4-3 8 6" /><path d="M5 5 25 25" /></svg>),
  play: () => (<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M4.5 2.9c0-.6.6-.9 1.1-.6l8 4.9c.5.3.5 1 0 1.3l-8 4.9c-.5.3-1.1 0-1.1-.6z" /></svg>),
  stop: () => (<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><rect x="3.5" y="3.5" width="9" height="9" rx="2" /></svg>),
  skip: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.7"><path d="M2.5 8h9M8.5 4.5 12 8l-3.5 3.5M13.5 3.5v9" /></svg>),
  refresh: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.7"><path d="M13 3v3.5H9.5" /><path d="M12.7 6.3A5.2 5.2 0 1 0 13 10" /></svg>),
  sun: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.7"><circle cx="8" cy="8" r="3" /><path d="M8 1.5v1.6M8 12.9v1.6M1.5 8h1.6M12.9 8h1.6M3.4 3.4l1.1 1.1M11.5 11.5l1.1 1.1M3.4 12.6l1.1-1.1M11.5 4.5l1.1-1.1" /></svg>),
  calendar: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.7"><rect x="2.25" y="3.25" width="11.5" height="10.5" rx="2.5" /><path d="M2.25 6.75h11.5M5.5 1.75v3M10.5 1.75v3" /></svg>),
  sensor: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.7"><circle cx="8" cy="8" r="1.4" /><path d="M5.2 5.2a4 4 0 0 0 0 5.6M10.8 5.2a4 4 0 0 1 0 5.6M3 3a7.1 7.1 0 0 0 0 10M13 3a7.1 7.1 0 0 1 0 10" /></svg>),
  cloudRain: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.6"><path d="M4.6 9.5a3 3 0 0 1-.2-6 3.8 3.8 0 0 1 7.3 1A2.6 2.6 0 0 1 11.4 9.5z" /><path d="M5.5 11.5 5 13M8.5 11.5 8 13M11.5 11.5 11 13" /></svg>),
  doorbell: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.6"><path d="M4 11.5V7.2a4 4 0 0 1 8 0v4.3M2.75 11.5h10.5M6.6 13.8a1.6 1.6 0 0 0 2.8 0" /></svg>),
  ball: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.6"><circle cx="8" cy="8" r="6" /><path d="M2.2 6.5c3 .4 5.200 2.600 5.800 5.700M13.800 6.500c-3 .4-5.200 2.600-5.800 5.700M8 2v12M2 8h12" /></svg>),
  hand: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.7"><path d="M4.5 2.9c0-.6.6-.9 1.1-.6l8 4.9c.5.3.5 1 0 1.3l-8 4.9c-.5.3-1.1 0-1.1-.6z" /></svg>),
  arrow: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.7"><path d="M2.5 8h10M9 4.5 12.5 8 9 11.5" /></svg>),
  grip: () => (<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><circle cx="5.5" cy="3.5" r="1.3" /><circle cx="10.5" cy="3.5" r="1.3" /><circle cx="5.5" cy="8" r="1.3" /><circle cx="10.5" cy="8" r="1.3" /><circle cx="5.5" cy="12.5" r="1.3" /><circle cx="10.5" cy="12.5" r="1.3" /></svg>),
  up: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.7"><path d="m3.5 10 4.5-4.5 4.5 4.5" /></svg>),
  down: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.7"><path d="m3.5 6 4.5 4.5 4.5-4.5" /></svg>),
  caret: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.7"><path d="m4 6 4 4 4-4" /></svg>),
  trash: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.7"><path d="M2.75 4.25h10.5M6.25 4.25V2.75h3.5v1.5M4.25 4.25l.6 8.6a1.2 1.2 0 0 0 1.2 1.15h3.9a1.2 1.2 0 0 0 1.2-1.15l.6-8.6" /></svg>),
  plus: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.7"><path d="M8 3v10M3 8h10" /></svg>),
  back: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.7"><path d="M10 3 5 8l5 5" /></svg>),
  search: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.7"><circle cx="7" cy="7" r="4.5" /><path d="m10.5 10.5 3 3" /></svg>),
  video: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.7"><rect x="1.75" y="4" width="9" height="8" rx="2" /><path d="m10.75 7 3.5-2v6l-3.5-2" /></svg>),
  card: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.7"><rect x="2" y="2" width="12" height="12" rx="2.5" /><path d="M2 8.5h12M5 11h3" /></svg>),
  pin: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.7"><path d="M8 14s4.5-4.1 4.5-7.6a4.5 4.5 0 0 0-9 0C3.5 9.9 8 14 8 14Z" /><circle cx="8" cy="6.5" r="1.6" /></svg>),
  x: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.7"><path d="m4.5 4.5 7 7M11.5 4.5l-7 7" /></svg>),
  tv: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.6"><rect x="1.75" y="2.75" width="12.5" height="8.5" rx="2" /><path d="M5.5 14h5" /></svg>),
  speaker: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.6"><rect x="4" y="1.75" width="8" height="12.5" rx="2.5" /><circle cx="8" cy="9.5" r="2" /><path d="M8 4.75v.1" /></svg>),
  box: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.6"><rect x="2" y="5.25" width="12" height="6" rx="1.8" /><path d="M5 13.25h6" /></svg>),
  noNet: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.6"><path d="M1.75 6.2a9 9 0 0 1 3.1-1.95M8 3.5a9 9 0 0 1 6.25 2.7M4 8.6a6 6 0 0 1 2.2-1.35M11.8 8.6a5.9 5.9 0 0 0-1.4-1M6.3 11a3 3 0 0 1 3.4 0M8 13.5v.1M2.5 2.5l11 11" /></svg>),
  net: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.6"><path d="M1.75 6.2a9 9 0 0 1 12.5 0M4 8.6a6 6 0 0 1 8 0M6.3 11a3 3 0 0 1 3.4 0M8 13.5v.1" /></svg>),
  lock: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.6"><rect x="3" y="7" width="10" height="7.25" rx="2" /><path d="M5.25 7V5a2.75 2.75 0 0 1 5.5 0v2" /></svg>),
  plug: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.6"><path d="M5.5 1.75v3M10.5 1.75v3M3.75 4.75h8.5v2.5a4.25 4.25 0 0 1-8.5 0zM8 11.5v2.75" /></svg>),
  nowPlaying: () => (<svg viewBox="0 0 16 16" {...svg} stroke-width="1.6"><rect x="1.75" y="2.75" width="12.5" height="8.5" rx="2" /><path d="M6.6 5.2v3.6L9.8 7z" fill="currentColor" stroke-width="1.2" /><path d="M5.5 14h5" /></svg>),
  photoPlain: () => (<svg viewBox="0 0 30 30" {...svg} stroke-width="1.6"><rect x="3.5" y="6.5" width="23" height="17" rx="4" /><path d="m3.5 19.5 6-5 5 4 4-3 8 6" /><path d="M5 5 25 25" /></svg>),
};

const PILL_CLASS: Readonly<Record<PillTone, string>> = {
  neutral: '', live: 'pill--live', busy: 'pill--busy', red: 'pill--red',
};

export interface PillProps {
  readonly text: string;
  readonly tone: PillTone;
  readonly overlay?: boolean;
}

export function Pill({ text, tone, overlay = false }: PillProps) {
  return <span class={`pill ${overlay ? 'pill--overlay ' : ''}${PILL_CLASS[tone]}`.trim()}>{text}</span>;
}

export interface ButtonProps {
  readonly label: string;
  readonly icon?: keyof typeof Icon;
  readonly primary?: boolean;
  readonly small?: boolean;
  readonly disabled?: boolean;
  readonly busy?: boolean;
  readonly type?: 'button' | 'submit';
  readonly onClick?: () => void;
}

export function Button({ label, icon, primary = false, small = false, disabled = false, busy = false, type = 'button', onClick }: ButtonProps) {
  const cls = ['btn', primary && 'btn--primary', small && 'btn--small', busy && 'is-busy'].filter(Boolean).join(' ');
  return (
    <button class={cls} type={type} disabled={disabled || busy} aria-busy={busy || undefined} onClick={onClick}>
      {icon ? Icon[icon]() : null}
      {label}
    </button>
  );
}

export interface NoticeProps {
  readonly tone: 'info' | 'error';
  readonly title: string;
  readonly children?: ComponentChildren;
  readonly actions?: ComponentChildren;
}

export function Notice({ tone, title, children, actions }: NoticeProps) {
  const error = tone === 'error';
  return (
    <div
      class={`notice ${error ? 'notice--error' : 'surface notice--info'}`}
      role={error ? 'alert' : 'status'}
    >
      {error ? Icon.alert() : Icon.info()}
      <div>
        <strong>{title}</strong>
        {children}
      </div>
      {actions ? <div class="notice__actions">{actions}</div> : null}
    </div>
  );
}

export interface CropImageProps extends Omit<JSX.HTMLAttributes<HTMLDivElement>, 'size'> {
  readonly url: string;
  readonly frame: Size;
  readonly crop: Square;
}

/** Paints the crop square of the source frame into a square box (same mapping the HomeView uses). */
export function CropImage({ url, frame, crop, ...rest }: CropImageProps) {
  const [ref, width] = useElementWidth<HTMLDivElement>();
  const k = width > 0 ? width / crop.size : 0;
  const style = k
    ? {
        backgroundImage: `url(${url})`,
        backgroundSize: `${frame.w * k}px ${frame.h * k}px`,
        backgroundPosition: `${-crop.x * k}px ${-crop.y * k}px`,
      }
    : {};
  return <div {...rest} ref={ref} style={style} />;
}
