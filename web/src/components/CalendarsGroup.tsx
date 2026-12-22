// Settings › Calendars: the Home Assistant calendars the agenda and the next-up chip read. Styling over
// calendarsForm.ts, so a TDD exception.
import { useState } from 'preact/hooks';
import type { Api, HaEntity } from '../api';
import { MAX_CALENDARS, addCalendar, removeCalendar } from '../calendarsForm';
import type { FieldErrors } from '../formRules';
import { GroupFoot } from '../pages/common';
import { calendarProblem } from '../staleNotice';
import { EntityPicker } from './EntityPicker';
import { Icon } from './ui';

export interface CalendarsGroupProps {
  readonly api: Api;
  readonly draft: readonly string[];
  readonly original: readonly string[];
  readonly errors: FieldErrors;
  /** From the director's status: why a saved calendar couldn't be loaded, by entity id. */
  readonly loadErrors?: Readonly<Record<string, string>>;
  readonly onChange: (calendars: readonly string[]) => void;
}

export function CalendarsGroup({ api, draft, original, errors, loadErrors = {}, onChange }: CalendarsGroupProps) {
  // The names the picker showed this visit; a calendar saved earlier shows its entity id alone.
  const [names, setNames] = useState<Readonly<Record<string, string>>>({});
  const changed = draft.length !== original.length || draft.some((id, i) => id !== original[i]);
  const listError = errors.calendars ?? null;
  return (
    <section class="group" aria-labelledby="g-calendars">
      <h2 class="group__label" id="g-calendars">Calendars</h2>
      <ul class={changed ? 'list surface is-changed' : 'list surface'}>
        {draft.map((id, i) => {
          const loadError = loadErrors[id];
          const error = errors[`calendars.${i}`] ?? (loadError ? calendarProblem(loadError) : null);
          const label = names[id] ?? id;
          return (
            <li key={id}>
              <span class="k">{label}{error ? <small class="v--error">{error}</small> : null}</span>
              <span class="v">
                {names[id] ? <span class="v__line mono">{id}</span> : null}
              </span>
              <button class="btn btn--icon" type="button" aria-label={`Remove ${label}`} onClick={() => onChange(removeCalendar(draft, i))}>{Icon.trash()}</button>
            </li>
          );
        })}
        {draft.length < MAX_CALENDARS ? (
          <li class="stack">
            <span class="k" id="calendar-add">Add a calendar</span>
            <EntityPicker api={api} entity={null} entityId="" invalid={false} labelledBy="calendar-add" domain="calendar"
              placeholder="Pick a calendar" showState={false}
              onPick={(e: HaEntity) => {
                setNames({ ...names, [e.entity_id]: e.name });
                onChange(addCalendar(draft, e.entity_id));
              }} />
          </li>
        ) : null}
      </ul>
      <GroupFoot error={listError}>
        The agenda and the next-up chip read today’s events from these, merged into one list. Needs Home Assistant. Up to {MAX_CALENDARS}.
      </GroupFoot>
    </section>
  );
}
