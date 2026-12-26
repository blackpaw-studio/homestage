// The Card editor's event layout: the event type, name, age and the player whose song shows.
// Styling and wiring, so a TDD exception; the logic is in eventForm.ts.
import type { Api, AppleTv, EventCard, EventType, HaEntity } from '../api';
import { MAX_EVENT_AGE, MAX_EVENT_NAME, eventPlayerId, setEventAge, setEventName, setEventPlayer } from '../eventForm';
import type { FieldErrors } from '../formRules';
import { backendOf, emptyKey } from '../haPlayerModel';
import { GroupFoot } from '../pages/common';
import { BackendSeg, HaPlayerPick } from './HaPlayerFields';
import { AppleTvPicker } from './NowPlayingSource';

const EVENT_TYPES: readonly (readonly [EventType, string])[] = [['birthday', 'Birthday']];

export interface EventFieldsProps {
  readonly api: Api;
  readonly event: EventCard;
  readonly errors: FieldErrors;
  readonly entities: Readonly<Record<string, HaEntity>>;
  readonly appleTvs: readonly AppleTv[] | null;
  readonly onChange: (event: EventCard) => void;
  readonly onPicked: (entity: HaEntity) => void;
}

export function EventFields({ api, event, errors, entities, appleTvs, onChange, onPicked }: EventFieldsProps) {
  const backend = backendOf(event.player ?? {});
  const picked = eventPlayerId(event);
  const nameError = errors['card.event.name'] ?? null;
  const ageError = errors['card.event.age'] ?? null;
  return (
    <>
      <section class="group" aria-labelledby="g-event">
        <h2 class="group__label" id="g-event">Event</h2>
        <ul class="list surface">
          <li>
            <label class="k" for="event-type">Type</label>
            <select class="select" id="event-type" value={event.type}
              onChange={(e) => onChange({ ...event, type: e.currentTarget.value as EventType })}>
              {EVENT_TYPES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </li>
          <li class="name-row">
            <label class="k" for="event-name">Who it’s for</label>
            <input class="text" id="event-name" type="text" autocomplete="off" maxlength={MAX_EVENT_NAME} placeholder="Robin"
              aria-describedby="event-msg" aria-invalid={nameError ? true : undefined} value={event.name}
              onInput={(e) => onChange(setEventName(event, e.currentTarget.value))} />
          </li>
          <li class="name-row">
            <label class="k" for="event-age">Age (optional)</label>
            <input class="text" id="event-age" type="number" inputmode="numeric" min={1} max={MAX_EVENT_AGE} step={1}
              aria-describedby="event-msg" aria-invalid={ageError ? true : undefined} value={event.age ?? ''}
              onInput={(e) => onChange(setEventAge(event, e.currentTarget.value === '' ? null : Number(e.currentTarget.value)))} />
          </li>
        </ul>
        <GroupFoot id="event-msg" error={nameError ?? ageError}>The card says “Happy Birthday” with this name. Leave the age empty to leave it off.</GroupFoot>
      </section>

      <section class="group" aria-labelledby="g-song">
        <h2 class="group__label" id="g-song">Song (optional)</h2>
        <ul class="list surface" style={backend === 'ha' ? { overflow: 'visible' } : undefined}>
          <BackendSeg value={backend} onChange={(b) => b !== backend && onChange(setEventPlayer(event, emptyKey(b)))} />
          {backend === 'ha' ? (
            <li class="stack">
              <span class="k" id="event-player-label">Media player</span>
              <HaPlayerPick api={api} entityId={picked} entity={entities[picked] ?? null}
                invalid={'card.event.player.entity_id' in errors} labelledBy="event-player-label"
                onPick={(e) => { onPicked(e); onChange(setEventPlayer(event, { entity_id: e.entity_id })); }} />
            </li>
          ) : null}
          {picked ? (
            <li>
              <button class="btn btn--small" type="button" onClick={() => onChange(setEventPlayer(event, emptyKey(backend)))}>{'Don’t show a song'}</button>
            </li>
          ) : null}
        </ul>
        <GroupFoot error={errors['card.event.player.entity_id'] ?? null}>Pick which player’s song to show. The card shows it while it plays.</GroupFoot>
      </section>
      {backend === 'ha' ? null : (
        <AppleTvPicker devices={appleTvs} value={picked} error={errors['card.event.player.device_id'] ?? null}
          onChange={(device_id) => onChange(setEventPlayer(event, { device_id }))} />
      )}
    </>
  );
}
