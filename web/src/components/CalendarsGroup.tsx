// Settings › Calendars: one list of everything the agenda and the next-up chip read: Home Assistant entities, ICS
// links and CalDAV accounts. Styling over calendarsForm.ts and calendarSourcesForm.ts, so a TDD exception.
import { useState } from 'preact/hooks';
import type { Api, HaEntity, HaLink } from '../api';
import {
  CALDAV_PRESETS, addSource, calendarCount, linkLabel, newAccount, newLink, removeSource, replaceSource, sourceErrorText,
  type LinkDraft, type SourceDraft,
} from '../calendarSourcesForm';
import { MAX_CALENDARS, addCalendar, removeCalendar } from '../calendarsForm';
import type { FieldErrors } from '../formRules';
import { GroupFoot } from '../pages/common';
import { calendarProblem } from '../staleNotice';
import { AddCalendar, type CalendarKind } from './AddCalendar';
import { CalDavAccount } from './CalDavAccount';
import { EntityPicker } from './EntityPicker';
import { Icon } from './ui';

export interface CalendarsGroupProps {
  readonly api: Api;
  readonly ha: HaLink;
  readonly draft: readonly string[];
  readonly original: readonly string[];
  readonly sources: readonly SourceDraft[];
  readonly originalSources: readonly SourceDraft[];
  /** Changes after a save or a discard, so open forms and check results start over. */
  readonly resetKey: number;
  readonly errors: FieldErrors;
  /** From the director's status: why a saved calendar couldn't be loaded. */
  readonly loadErrors?: Readonly<Record<string, string>>;
  readonly onChange: (calendars: readonly string[]) => void;
  readonly onSourcesChange: (sources: readonly SourceDraft[]) => void;
}

export function CalendarsGroup(props: CalendarsGroupProps) {
  const { api, ha, draft, original, sources, originalSources, resetKey, errors, loadErrors = {}, onChange, onSourcesChange } = props;
  // The names the picker showed this visit; a calendar saved earlier shows its entity id alone.
  const [names, setNames] = useState<Readonly<Record<string, string>>>({});
  const [picking, setPicking] = useState(false);
  const changed = JSON.stringify([draft, sources]) !== JSON.stringify([original, originalSources]);
  const room = MAX_CALENDARS - calendarCount(draft.length, sources);
  const listError = errors.calendars ?? errors.calendar_sources ?? null;
  const add = (kind: CalendarKind) => {
    setPicking(kind === 'ha');
    if (kind === 'ics') onSourcesChange(addSource(sources, newLink()));
    if (kind === 'caldav') onSourcesChange(addSource(sources, newAccount(CALDAV_PRESETS[0]?.server ?? '')));
  };
  return (
    <section class="group" aria-labelledby="g-calendars">
      <h2 class="group__label" id="g-calendars">Calendars</h2>
      {/* list--menus: no clipping, so the Add menu can open past the list's edge. */}
      <ul class={changed ? 'list surface list--menus is-changed' : 'list surface list--menus'}>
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
        {sources.map((source, i) => {
          const key = `${source.id ?? source.key}:${resetKey}`;
          const change = (next: SourceDraft) => onSourcesChange(replaceSource(sources, i, next));
          const remove = () => onSourcesChange(removeSource(sources, i));
          return source.kind === 'ics'
            ? <LinkRow key={key} link={source} index={i} errors={errors} loadErrors={loadErrors} onChange={change} onRemove={remove} />
            : <CalDavAccount key={key} api={api} account={source} original={originalSources} index={i} errors={errors}
                loadErrors={loadErrors} room={room} onChange={change} onRemove={remove} />;
        })}
        {picking && room > 0 ? (
          <li class="stack">
            <span class="k" id="calendar-add">Home Assistant calendar</span>
            <EntityPicker api={api} entity={null} entityId="" invalid={false} labelledBy="calendar-add" domain="calendar"
              placeholder="Pick a calendar" showState={false}
              onPick={(e: HaEntity) => {
                setNames({ ...names, [e.entity_id]: e.name });
                setPicking(false);
                onChange(addCalendar(draft, e.entity_id));
              }} />
          </li>
        ) : null}
        {room > 0 ? <li><AddCalendar haConfigured={ha !== 'unconfigured'} onAdd={add} /></li> : null}
      </ul>
      <GroupFoot error={listError}>
        The agenda and the next-up chip read today’s events from these, merged into one list. Up to {MAX_CALENDARS}.
      </GroupFoot>
    </section>
  );
}

/** A link shows its host and name once saved; the address itself is write-only. */
function LinkRow({ link, index, errors, loadErrors, onChange, onRemove }: {
  readonly link: LinkDraft;
  readonly index: number;
  readonly errors: FieldErrors;
  readonly loadErrors: Readonly<Record<string, string>>;
  readonly onChange: (link: LinkDraft) => void;
  readonly onRemove: () => void;
}) {
  const id = `link-${link.id ?? link.key}`;
  const error = errors[`calendar_sources.${index}.url`] ?? null;
  const loadError = sourceErrorText(link, loadErrors).account;
  const label = linkLabel(link);
  const replacing = link.url !== undefined;
  // The name alone can change: the director keeps a saved link that isn't sent.
  const [renaming, setRenaming] = useState(false);
  const editing = replacing || Boolean(error);
  return (
    <li class="stack">
      <span class="label-line">
        <span class="k">
          {label}
          <small>{link.id === null ? 'ICS or webcal link' : 'Link set'}</small>
          {loadError ? <small class="v--error">{loadError}</small> : null}
        </span>
        <span class="cal-actions">
          {link.id !== null && !editing && !renaming ? (
            <button class="btn btn--small" type="button" onClick={() => setRenaming(true)}>Rename</button>
          ) : null}
          {link.id !== null ? (
            <button class="btn btn--small" type="button" onClick={() => onChange({ ...link, url: replacing ? undefined : '' })}>
              {replacing ? 'Keep saved link' : 'Replace link'}
            </button>
          ) : null}
          <button class="btn btn--icon" type="button" aria-label={`Remove ${label}`} onClick={onRemove}>{Icon.trash()}</button>
        </span>
      </span>
      {editing ? (
        <>
          <label class="hint hint--flush" for={`${id}-url`}>Link</label>
          <input class="wide" id={`${id}-url`} type="url" spellcheck={false} autocomplete="off" placeholder="https://… or webcal://…"
            value={link.url ?? ''} aria-invalid={error ? true : undefined} onInput={(e) => onChange({ ...link, url: e.currentTarget.value })} />
          {error ? <small class="v--error">{error}</small> : null}
        </>
      ) : null}
      {editing || renaming ? (
        <>
          <label class="hint hint--flush" for={`${id}-name`}>Name (optional)</label>
          <input class="wide" id={`${id}-name`} type="text" maxLength={60} autocomplete="off" value={link.name}
            onInput={(e) => onChange({ ...link, name: e.currentTarget.value })} />
        </>
      ) : null}
    </li>
  );
}
