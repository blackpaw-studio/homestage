// Small Apple TV views shared by Settings, Add Apple TV, the source and rule editors and the
// Dashboard: the status capsule and the one line of what's playing (np.css). Styling, so a TDD
// exception; the words come from atvModel.ts.
import type { AppleTv } from '../api';
import { appleTvArtworkUrl } from '../api';
import { nowLine, statusOf, type NowLineView } from '../atvModel';
import type { TextPart } from '../ruleText';
import { Icon } from './ui';

export const TextParts = ({ parts }: { readonly parts: readonly TextPart[] }) => (
  <>{parts.map((p, i) => (p.bold ? <b key={i}>{p.text}</b> : <span key={i}>{p.text}</span>))}</>
);

const TONE_CLASS: Readonly<Record<NowLineView['tone'], string>> = {
  live: ' is-live', plain: '', quiet: ' is-quiet', error: ' is-error',
};

/** Connected (neutral dot), Connecting… (breathing dot), Needs re-pair (red). */
export function AtvStatus({ atv }: { readonly atv: AppleTv }) {
  const s = statusOf(atv);
  if (s.tone === 'error') return <span class="atv-status is-error">{Icon.alert()}{s.label}</span>;
  return <span class={`atv-status${s.tone === 'busy' ? ' is-busy' : ''}`}><span class="dot" />{s.label}</span>;
}

/** What changes when the item changes, so the artwork chip reloads with it. */
const artVersion = (atv: AppleTv): string => {
  const np = atv.now_playing;
  return np ? [np.app_id, np.series, np.title, np.artist].map((x) => x ?? '').join('|') : '';
};

export interface NowLineProps {
  readonly atv: AppleTv;
  /** Lead with the artwork chip when there is art. */
  readonly art?: boolean;
  /** A precomputed line (the Dashboard's wording); defaults to the Settings wording. */
  readonly line?: NowLineView;
  /** A small device label before the line (several Apple TVs on the Dashboard). */
  readonly label?: string | null;
}

export function NowLine({ atv, art = true, line, label = null }: NowLineProps) {
  const view = line ?? nowLine(atv, { art });
  const url = view.art ? appleTvArtworkUrl(atv.id, artVersion(atv)) : null;
  return (
    <span class={`np-line${TONE_CLASS[view.tone]}`}>
      {url ? <span class="np-art" style={{ backgroundImage: `url("${url}")` }} aria-hidden="true" /> : null}
      <span>{label ? <><small>{label}</small> </> : null}<TextParts parts={view.parts} /></span>
    </span>
  );
}
