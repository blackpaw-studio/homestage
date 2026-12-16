// A list of state values as chips: typed in (Enter or a comma adds) and removed with each chip's ×.
import { useRef, useState } from 'preact/hooks';
import { MAX_ANY_OF, MAX_ANY_OF_LENGTH, addAnyOfValues, focusAfterRemove } from '../ruleForm';
import { Icon } from './ui';

export interface ValueListProps {
  /** The id of the visible label that names the list. */
  readonly labelledBy: string;
  readonly values: readonly string[];
  readonly invalid: boolean;
  readonly onChange: (values: readonly string[]) => void;
}

export function ValueList({ labelledBy, values, invalid, onChange }: ValueListProps) {
  const [q, setQ] = useState('');
  const box = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  // Never `disabled`: the input may hold focus when the list fills, and a disabled element drops it.
  const full = values.length >= MAX_ANY_OF;
  const commit = (typed: string) => {
    const next = addAnyOfValues(values, typed);
    if (next !== values) onChange(next);
    setQ('');
  };
  const remove = (at: number) => {
    const target = focusAfterRemove(values.length, at);
    onChange(values.filter((_, i) => i !== at));
    // After the re-render: the chip that took the removed one's place, else the one before it, else the input.
    requestAnimationFrame(() => {
      const chips = box.current?.querySelectorAll<HTMLButtonElement>('.chip button');
      (target === null ? input.current : chips?.[target] ?? input.current)?.focus();
    });
  };
  return (
    <div class="chips-box" role="group" aria-labelledby={labelledBy} aria-invalid={invalid || undefined} ref={box}>
      {values.map((v, i) => (
        <span class="chip" key={v}>{v}
          <button type="button" aria-label={`Remove ${v}`} onClick={() => remove(i)}>{Icon.x()}</button></span>
      ))}
      <input ref={input} type="text" aria-label="Add a state" maxLength={MAX_ANY_OF_LENGTH} autocomplete="off" value={full ? '' : q}
        placeholder={full ? `Up to ${MAX_ANY_OF} states. Remove one to add another.` : 'Type a state, then Enter'}
        aria-disabled={full || undefined} readOnly={full}
        onInput={(e) => {
          if (full) return;
          const text = e.currentTarget.value;
          if (text.includes(',')) commit(text);
          else setQ(text);
        }}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            if (!full) commit(q);
          }
        }}
        onBlur={() => { if (!full && q.trim()) commit(q); }} />
      <span class="visually-hidden" aria-live="polite">{values.length === 1 ? '1 state' : `${values.length} states`}</span>
    </div>
  );
}
