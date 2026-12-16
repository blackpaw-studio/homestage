// A list of state values as chips: typed in (Enter or a comma adds) and removed with each chip's ×.
import { useState } from 'preact/hooks';
import { MAX_ANY_OF, MAX_ANY_OF_LENGTH, addAnyOfValues } from '../ruleForm';
import { Icon } from './ui';

export interface ValueListProps {
  /** Names the list for assistive tech, e.g. "States". */
  readonly label: string;
  readonly values: readonly string[];
  readonly invalid: boolean;
  readonly onChange: (values: readonly string[]) => void;
}

export function ValueList({ label, values, invalid, onChange }: ValueListProps) {
  const [q, setQ] = useState('');
  const full = values.length >= MAX_ANY_OF;
  const commit = (typed: string) => {
    const next = addAnyOfValues(values, typed);
    if (next !== values) onChange(next);
    setQ('');
  };
  return (
    <div class="chips-box" role="group" aria-label={label} aria-invalid={invalid || undefined}>
      {values.map((v) => (
        <span class="chip" key={v}>{v}
          <button type="button" aria-label={`Remove ${v}`} onClick={() => onChange(values.filter((x) => x !== v))}>{Icon.x()}</button></span>
      ))}
      <input type="text" aria-label={`Add to ${label.toLowerCase()}`} maxLength={MAX_ANY_OF_LENGTH} autocomplete="off" value={q}
        placeholder={full ? `Up to ${MAX_ANY_OF} states` : 'Type a state, then Enter'} disabled={full}
        onInput={(e) => {
          const text = e.currentTarget.value;
          if (text.includes(',')) commit(text);
          else setQ(text);
        }}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            commit(q);
          }
        }}
        onBlur={() => { if (q.trim()) commit(q); }} />
      <span class="visually-hidden" aria-live="polite">{values.length === 1 ? '1 state' : `${values.length} states`}</span>
    </div>
  );
}
