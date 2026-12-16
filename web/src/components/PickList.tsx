// The focused flows' pick list pieces: radio rows, the scanning skeleton, "Enter IP instead" and
// Scan again, and the IP form. Target-agnostic: the receiver wizard and Add Apple TV both use them.
import type { ComponentChildren } from 'preact';
import { Button, Icon } from './ui';

export type PickTile = 'tv' | 'box' | 'speaker';

export interface PickProps {
  readonly group: string;
  readonly checked: boolean;
  readonly onPick: () => void;
  readonly title: ComponentChildren;
  readonly meta: ComponentChildren;
  readonly tile?: PickTile;
  readonly mono?: boolean;
  /** Shown but not pickable (an Apple TV that's already added), dimmed with an Added tag. */
  readonly added?: boolean;
}

interface PickBodyProps {
  readonly title: ComponentChildren;
  readonly meta: ComponentChildren;
  readonly mono: boolean;
  readonly added: boolean;
}

const PickBody = ({ title, meta, mono, added }: PickBodyProps) => (
  <span class="pick__body">
    <span class={`pick__title${mono ? ' mono' : ''}`}>{title}{added ? <> <span class="tag">Added</span></> : null}</span>
    <span class="pick__meta">{meta}</span>
  </span>
);

export function PickRow({ group, checked, onPick, title, meta, tile, mono = false, added = false }: PickProps) {
  const tileEl = tile ? <span class="tile">{Icon[tile]()}</span> : null;
  if (added) {
    return <li><div class="pick is-disabled" aria-disabled="true">{tileEl}<PickBody title={title} meta={meta} mono={mono} added /></div></li>;
  }
  return (
    <li>
      <label class="pick">
        <input type="radio" name={group} checked={checked} onChange={onPick} />
        {tileEl}
        <PickBody title={title} meta={meta} mono={mono} added={false} />
        <span class="pick__mark">{Icon.check()}</span>
      </label>
    </li>
  );
}

const SkeletonRow = ({ w1, w2 }: { readonly w1: number; readonly w2: number }) => (
  <li><div class="pick is-skel"><span class="tile skeleton" />
    <span class="pick__body"><span class="skel-line skeleton" style={{ width: `${w1}px`, height: '14px' }} />
      <span class="skel-line skeleton" style={{ width: `${w2}px` }} /></span></div></li>
);

/** Three placeholder rows while discovery runs. */
export const ScanningGroup = () => (
  <div class="pick-group" aria-busy="true">
    <div class="pick-group__label">Searching <span>This takes a few seconds</span></div>
    <ul class="picks"><SkeletonRow w1={140} w2={190} /><SkeletonRow w1={110} w2={170} /><SkeletonRow w1={124} w2={150} /></ul>
  </div>
);

export interface ScanStatusProps {
  readonly busy: boolean;
  readonly onEnterIp: () => void;
  readonly onRescan: () => void;
}

/** "Not in the list? Enter IP instead" and Scan again, under the results. */
export const ScanStatus = ({ busy, onEnterIp, onRescan }: ScanStatusProps) => (
  <div class="scan-status">
    <span class="wz-note">Not in the list? <button class="link-btn" type="button" style={{ fontSize: 'inherit' }}
      onClick={onEnterIp}>Enter IP instead</button></span>
    <Button small label="Scan again" icon="refresh" disabled={busy} onClick={onRescan} />
  </div>
);

export interface IpFormProps {
  /** "HomeView’s IP address". */
  readonly label: string;
  readonly value: string;
  readonly error: string | null;
  readonly busy: boolean;
  /** What to say while `busy` ("Checking 192.0.2.5…"); announced politely. */
  readonly busyText?: string;
  readonly onChange: (text: string) => void;
  readonly onCheck: () => void;
}

export function IpForm({ label, value, error, busy, busyText, onChange, onCheck }: IpFormProps) {
  const submit = (e: Event) => {
    e.preventDefault();
    onCheck();
  };
  return (
    <form class="field" onSubmit={submit} aria-busy={busy || undefined}>
      <label for="wz-ip">{label}</label>
      <div class="field__row">
        <input class="input" id="wz-ip" type="text" inputMode="decimal" autocomplete="off" spellcheck={false}
          value={value} aria-invalid={error ? 'true' : undefined} aria-describedby={error ? 'wz-ip-msg' : undefined}
          onInput={(e) => onChange(e.currentTarget.value)} />
        <Button type="submit" label={busy && busyText !== undefined ? 'Checking…' : 'Check'} busy={busy} disabled={!value.trim()} />
      </div>
      {busyText === undefined ? null : (
        <div class="checking" role="status" aria-live="polite">
          {busy ? <><span class="spin" aria-hidden="true" /><span>{busyText}</span></> : null}
        </div>
      )}
      {error ? <p class="field__msg error" id="wz-ip-msg">{Icon.alert()}<span>{error}</span></p> : null}
    </form>
  );
}
