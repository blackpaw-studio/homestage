// The focused flows' 4-digit code entry: the boxes over a hidden numeric input, and the
// "Code expires in 1:42 · Show a new code" line. Target-agnostic (receiver or Apple TV).
import { useEffect, useRef } from 'preact/hooks';
import { PIN_LENGTH, codeExpiresIn } from '../setupModel';

export interface PinBoxesProps {
  readonly pin: string;
  /** Typing is on; otherwise the boxes are inert. */
  readonly entering: boolean;
  readonly wrong: boolean;
  /** Refocuses the input when a new code shows. */
  readonly codeShownAt: number | null;
  /** "4-digit code from your HomeView". */
  readonly label: string;
  readonly onPin: (pin: string) => void;
}

export function PinBoxes({ pin, entering, wrong, codeShownAt, label, onPin }: PinBoxesProps) {
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (entering) input.current?.focus();
  }, [entering, codeShownAt]);
  const digits = Array.from({ length: PIN_LENGTH }, (_, i) => pin[i] ?? '');
  const current = entering && pin.length < PIN_LENGTH ? pin.length : -1;
  return (
    <div class={`pin${wrong ? ' is-wrong' : ''}`}>
      {digits.map((d, i) => <span key={i} class={`pin__box${i === current ? ' is-current' : ''}`}>{d}</span>)}
      <input ref={input} class="pin__input" aria-label={label} inputMode="numeric" pattern="[0-9]*"
        autocomplete="one-time-code" maxLength={PIN_LENGTH} value={pin} disabled={!entering}
        aria-invalid={wrong ? 'true' : undefined}
        onInput={(e) => {
          onPin(e.currentTarget.value);
          e.currentTarget.value = e.currentTarget.value.replace(/[^0-9]/g, '').slice(0, PIN_LENGTH);
        }} />
    </div>
  );
}

export interface PinMetaProps {
  readonly now: number;
  readonly codeShownAt: number | null;
  readonly busy: boolean;
  readonly onNewCode: () => void;
}

export const PinMeta = ({ now, codeShownAt, busy, onNewCode }: PinMetaProps) => (
  <p class="pin-meta"><span>Code expires in <b>{codeExpiresIn(now, codeShownAt ?? now)}</b></span>
    <button class="link-btn" type="button" disabled={busy} onClick={onNewCode}>Show a new code</button></p>
);
