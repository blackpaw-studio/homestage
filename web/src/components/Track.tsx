// A day track row: a rail, the window, and optional event and now markers.
import type { Rail } from '../track';

export interface TrackProps {
  readonly rail: Rail;
  readonly windows: ReadonlyArray<readonly [number, number]>;
  readonly neutral?: boolean;
  /** The sun event's minute on the rail. */
  readonly marker?: number | null;
  readonly now?: number | null;
}

export function Track({ rail, windows, neutral = false, marker = null, now = null }: TrackProps) {
  const end = rail.start + rail.span;
  const pct = (m: number) => `${((Math.min(Math.max(m, rail.start), end) - rail.start) / rail.span) * 100}%`;
  const within = (m: number | null): m is number => m !== null && m >= rail.start && m <= end;
  return (
    <li class="track-row">
      <div class="track" aria-hidden="true">
        <div class="track__rail" />
        {windows.map(([a, b]) => (
          <div
            key={`${a}-${b}`}
            class={`track__window${neutral ? ' track__window--neutral' : ''}`}
            style={{ left: pct(a), width: `calc(${pct(b)} - ${pct(a)})` }}
          />
        ))}
        {within(marker) ? <div class="track__sunset" style={{ left: pct(marker) }} /> : null}
        {within(now) ? <div class="track__now" style={{ left: pct(now) }} /> : null}
        <div class="track__labels">{rail.labels.map((l, i) => <span key={i}>{l}</span>)}</div>
      </div>
    </li>
  );
}
