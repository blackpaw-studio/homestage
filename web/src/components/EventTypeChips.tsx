// The event types a pop-up rule listens for: chosen types as chips, typed in (Enter) or picked from the types the
// entity declares. None chosen means every type.
import { useState } from 'preact/hooks';
import { MAX_EVENT_TYPE_LENGTH, MAX_EVENT_TYPES } from '../ruleForm';
import { Icon } from './ui';

export interface EventTypeChipsProps {
  readonly labelledBy: string;
  readonly chosen: readonly string[] | null;
  /** The entity's declared `event_types`; empty or absent when it declares none. */
  readonly known?: readonly string[];
  readonly invalid: boolean;
  readonly onToggle: (type: string) => void;
}

export function EventTypeChips({ labelledBy, chosen, known = [], invalid, onToggle }: EventTypeChipsProps) {
  const [q, setQ] = useState('');
  const picked = chosen ?? [];
  const suggestions = known.filter((k) => !picked.includes(k));
  const add = () => {
    const v = q.trim();
    if (v && !picked.includes(v)) onToggle(v);
    setQ('');
  };
  return (
    <>
      <div class="chips-box" aria-invalid={invalid || undefined}>
        {picked.length ? picked.map((v) => (
          <span class="chip" key={v}>{v}
            <button type="button" aria-label={`Remove ${v}`} onClick={() => onToggle(v)}>{Icon.x()}</button></span>
        )) : <span class="any">Any type</span>}
        <input type="text" aria-labelledby={labelledBy} maxLength={MAX_EVENT_TYPE_LENGTH} autocomplete="off" value={q}
          placeholder={picked.length >= MAX_EVENT_TYPES ? 'Up to 16 types' : 'Type an event type, then Enter'}
          disabled={picked.length >= MAX_EVENT_TYPES} onInput={(e) => setQ(e.currentTarget.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              add();
            }
          }} />
      </div>
      {suggestions.length ? (
        <div class="chips-box" role="group" aria-label="Event types this entity reports">
          {suggestions.map((v) => (
            <button class="chip" type="button" key={v} aria-label={`Add ${v}`} style={{ cursor: 'pointer', paddingRight: '10px' }}
              onClick={() => onToggle(v)}>{v}</button>
          ))}
        </div>
      ) : null}
    </>
  );
}
