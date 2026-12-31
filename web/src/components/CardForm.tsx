// The Card kind of the source editor: title, layout, fields,
// the highlighted field (info), the delivery or progress roles, an image.* or camera.* picture (info and progress) and the entity the map follows (not progress).
// The event and briefing layouts have their own fields instead (EventFields, BriefingFields).
import type { JSX } from 'preact';
import type { Api, AppleTv, Card, CardLayout, DeliveryRole, HaEntity } from '../api';
import {
  IMAGE_DOMAINS,
  MAX_CARD_TITLE,
  MAX_PROGRESS_DETAILS,
  addDetail,
  moveDetail,
  removeDetail,
  setImage,
  setLayout,
  setProgressDetail,
  setProgressRole,
  setRole,
} from '../cardForm';
import { emptyBriefing, unitForLocale } from '../briefingForm';
import type { ProgressRole } from '../cardForm';
import { emptyEvent } from '../eventForm';
import type { FieldErrors } from '../formRules';
import { GroupFoot } from '../pages/common';
import { BriefingFields } from './BriefingFields';
import { ImageCropGroup } from './ImageCropGroup';
import { CardFields } from './CardFields';
import { EntityPicker } from './EntityPicker';
import { EventFields } from './EventFields';
import { Icon } from './ui';

export interface CardFormProps {
  readonly api: Api;
  readonly card: Card;
  readonly errors: FieldErrors;
  readonly entities: Readonly<Record<string, HaEntity>>;
  readonly now: Date;
  readonly tz: string;
  readonly mapKeyMissing: boolean;
  readonly onChange: (card: Card) => void;
  readonly onPicked: (entity: HaEntity) => void;
  /** A stream's overlay panel: always the progress layout, and no picture (the video is its picture). */
  readonly panel?: boolean;
  /** For an event card's song picker; null while the list loads. */
  readonly appleTvs?: readonly AppleTv[] | null;
}

const lead = (icon: JSX.Element) => <span class="lead">{icon}</span>;

const ROLE_ROWS: readonly { role: DeliveryRole; label: string; optional: boolean }[] = [
  { role: 'status', label: 'Order status', optional: false },
  { role: 'eta', label: 'Arrival time', optional: false },
  { role: 'origin', label: 'Restaurant', optional: true },
  { role: 'pin', label: 'PIN', optional: true },
];

const PROGRESS_ROWS: readonly { role: ProgressRole; label: string; none: string }[] = [
  { role: 'end', label: 'End', none: 'Pick a field' },
  { role: 'start', label: 'Start', none: 'None' },
  { role: 'percent', label: 'Percent', none: 'None' },
];

const LAYOUT_FOOT: Readonly<Record<CardLayout, string>> = {
  info: 'Info shows the fields, largest first.',
  delivery: 'Delivery follows the order through its phases: the countdown, the map, then the PIN at the door.',
  agenda: 'Agenda lists what is left on your calendars today, the next event first. Pick the calendars in Settings.',
  event: 'Event is a full-screen celebration: a birthday or New Year’s Eve.',
  briefing: 'Briefing is a full-screen morning summary: the weather, the next three days and today’s events. Pick the calendars in Settings.',
  progress: 'Progress is for a timer: when it ends, a bar for how far along it is and the time left. A washer, an oven, a print job.',
};

const PANEL_FOOT = 'A progress panel at the bottom of the video: when it ends, a bar and the time left.';

export function CardForm(props: CardFormProps) {
  const { api, card, errors, entities, mapKeyMissing, onChange, onPicked } = props;
  const set = (patch: Partial<Card>) => onChange({ ...card, ...patch });
  const image = card.image_entity;
  const tracker = card.map?.tracker_entity ?? '';
  const labels = card.fields.map((f, i) => ({ i, label: f.label.trim() })).filter((f) => f.label);
  const layout: CardLayout = card.layout ?? 'info';
  const delivery = layout === 'delivery';
  const progress = layout === 'progress';
  const event = layout === 'event';
  const details = card.progress?.details ?? [];
  const usedDetails = new Set(details);
  // These layouts have no fields, highlight, picture or map of their own.
  const ownForm = event || layout === 'briefing';
  return (
    <>
      <section class="group" aria-labelledby="g-card">
        <h2 class="group__label" id="g-card">Card</h2>
        <ul class="list surface">
          {event ? null : <li class="stack">
            <span class="label-line"><label class="k" for="card-title">Title</label><span class="count">{card.title.length} / {MAX_CARD_TITLE}</span></span>
            <input class="title-input" id="card-title" type="text" maxlength={MAX_CARD_TITLE} autocomplete="off" placeholder="Dinner is on the way"
              aria-describedby="card-title-msg" aria-invalid={errors['card.title'] ? true : undefined} value={card.title}
              onInput={(e) => set({ title: e.currentTarget.value })} />
          </li>}
          {props.panel ? null : <li>
            <label class="k" for="card-layout">Layout</label>
            <select class="select" id="card-layout" value={layout}
              onChange={(e) => onChange(setLayout(card, e.currentTarget.value as CardLayout, unitForLocale(navigator.language)))}>
              <option value="info">Info</option>
              <option value="delivery">Delivery</option>
              <option value="progress">Progress</option>
              <option value="agenda">Agenda</option>
              <option value="event">Event</option>
              <option value="briefing">Briefing</option>
            </select>
          </li>}
        </ul>
        {errors['card.title'] ? <GroupFoot id="card-title-msg" error={errors['card.title']} />
          : <GroupFoot>{props.panel ? PANEL_FOOT : LAYOUT_FOOT[layout]}</GroupFoot>}
      </section>

      {event ? <EventFields api={api} event={card.event ?? emptyEvent()} errors={errors} entities={entities}
        appleTvs={props.appleTvs ?? null} onChange={(next) => set({ event: next })} onPicked={onPicked} />
        : layout === 'briefing' ? <BriefingFields api={api} briefing={card.briefing ?? emptyBriefing()} errors={errors} entities={entities}
          onChange={(briefing) => set({ briefing })} onPicked={onPicked} />
          : layout === 'agenda' ? null : <CardFields {...props} />}

      {delivery ? (
        <section class="group" aria-labelledby="g-roles">
          <h2 class="group__label" id="g-roles">Delivery</h2>
          <ul class="list surface">
            {ROLE_ROWS.map(({ role, label, optional }) => {
              const value = card.delivery?.roles[role] ?? null;
              const error = errors[`card.delivery.roles.${role}`];
              return (
                <li key={role}>
                  <label class="k" for={`role-${role}`}>{label}</label>
                  <select class="select" id={`role-${role}`} aria-invalid={error ? true : undefined}
                    value={value === null ? '' : String(value)}
                    onChange={(e) => onChange(setRole(card, role, e.currentTarget.value === '' ? null : Number(e.currentTarget.value)))}>
                    <option value="">{optional ? 'None' : 'Pick a field'}</option>
                    {labels.map((f) => <option key={f.i} value={String(f.i)}>{f.label}</option>)}
                  </select>
                </li>
              );
            })}
          </ul>
          <GroupFoot error={ROLE_ROWS.map(({ role }) => errors[`card.delivery.roles.${role}`]).find(Boolean) ?? null}>
            Which field is which. The status values each phase stands for are set in the settings file (<span class="mono">status_phases</span>).
          </GroupFoot>
        </section>
      ) : null}

      {progress ? (
        <section class="group" aria-labelledby="g-progress">
          <h2 class="group__label" id="g-progress">Progress</h2>
          <ul class="list surface">
            {PROGRESS_ROWS.map(({ role, label, none }) => {
              const value = card.progress?.[role] ?? null;
              const error = errors[`card.progress.${role}`];
              return (
                <li key={role}>
                  <label class="k" for={`progress-${role}`}>{label}</label>
                  <select class="select" id={`progress-${role}`} aria-invalid={error ? true : undefined}
                    value={value === null ? '' : String(value)}
                    onChange={(e) => onChange(setProgressRole(card, role, e.currentTarget.value === '' ? null : Number(e.currentTarget.value)))}>
                    <option value="">{none}</option>
                    {labels.map((f) => <option key={f.i} value={String(f.i)}>{f.label}</option>)}
                  </select>
                </li>
              );
            })}
          </ul>
          <GroupFoot error={PROGRESS_ROWS.map(({ role }) => errors[`card.progress.${role}`]).find(Boolean) ?? null}>
            End is a time, or minutes left. The card reads “label time”, so name that field “Done”, not “Time left”. Start or Percent adds the bar.
          </GroupFoot>
          <h2 class="group__label" id="g-details">Details</h2>
          <ul class="list surface">
            {details.map((index, n) => {
              const error = errors[`card.progress.details.${n}`];
              return (
                <li key={n}>
                  <label class="k" for={`progress-detail-${n}`}>Detail {n + 1}</label>
                  <select class="select" id={`progress-detail-${n}`} aria-invalid={error ? true : undefined} value={String(index)}
                    onChange={(e) => onChange(setProgressDetail(card, n, Number(e.currentTarget.value)))}>
                    {labels.map((f) => <option key={f.i} value={String(f.i)} disabled={usedDetails.has(f.i) && f.i !== index}>{f.label}</option>)}
                  </select>
                  <button class="icon-btn" type="button" aria-label={`Move detail ${n + 1} up`} disabled={n === 0} onClick={() => onChange(moveDetail(card, n, n - 1))}>{Icon.up()}</button>
                  <button class="icon-btn" type="button" aria-label={`Move detail ${n + 1} down`} disabled={n === details.length - 1} onClick={() => onChange(moveDetail(card, n, n + 1))}>{Icon.down()}</button>
                  <button class="icon-btn icon-btn--danger" type="button" aria-label={`Remove detail ${n + 1}`} onClick={() => onChange(removeDetail(card, n))}>{Icon.trash()}</button>
                </li>
              );
            })}
            <li>
              <button class="btn btn--small" type="button" disabled={details.length >= MAX_PROGRESS_DETAILS || labels.every((f) => usedDetails.has(f.i))}
                onClick={() => onChange(addDetail(card, labels.find((f) => !usedDetails.has(f.i))?.i ?? -1))}>{Icon.plus()}Add detail</button>
            </li>
          </ul>
          <GroupFoot error={Object.entries(errors).find(([k]) => k.startsWith('card.progress.details.'))?.[1] ?? null}>
            Up to {MAX_PROGRESS_DETAILS}, on one line under the time: the first in white, the rest in grey.
          </GroupFoot>
        </section>
      ) : null}

      {delivery || progress || ownForm ? null : <section class="group" aria-labelledby="g-large">
        <h2 class="group__label" id="g-large">Highlight</h2>
        <ul class="list surface">
          <li>
            <label class="k" for="large">Show large</label>
            <select class="select" id="large" aria-invalid={errors['card.highlight_field'] ? true : undefined}
              value={card.highlight_field === null ? '' : String(card.highlight_field)}
              onChange={(e) => set({ highlight_field: e.currentTarget.value === '' ? null : Number(e.currentTarget.value) })}>
              <option value="">None</option>
              {labels.map((f) => <option key={f.i} value={String(f.i)}>{f.label}</option>)}
            </select>
          </li>
        </ul>
        <GroupFoot error={errors['card.highlight_field'] ?? null}>One field gets a big slot that reads from across the room, like a PIN or a code.</GroupFoot>
      </section>}

      {delivery || ownForm || props.panel ? null : <section class="group" aria-labelledby="g-pic">
        <h2 class="group__label" id="g-pic">Picture</h2>
        <ul class="list surface">
          <li class="stack">
            <span class="k" id="pic-label">Image entity</span>
            <div class="combo__row">
              <EntityPicker api={api} entity={image ? entities[image] ?? null : null} entityId={image ?? ''} domain={IMAGE_DOMAINS}
                invalid={Boolean(errors['card.image_entity'])} labelledBy="pic-label" placeholder="None" lead={lead(Icon.photoPlain())} showState={false}
                onPick={(e) => {
                  onPicked(e);
                  onChange(setImage(card, e.entity_id));
                }} />
              {image ? <button class="icon-btn" type="button" aria-label="Clear image" onClick={() => onChange(setImage(card, null))}>{Icon.x()}</button> : null}
            </div>
          </li>
        </ul>
        <GroupFoot error={errors['card.image_entity'] ?? null}>{progress
          ? <>A <span class="mono">camera.*</span> or <span class="mono">image.*</span> entity behind the card. A camera refreshes every few seconds and shows when its last snapshot was taken.</>
          : <>An <span class="mono">image.*</span> or <span class="mono">camera.*</span> entity, such as a courier photo. Left off while it has no picture.</>}</GroupFoot>
      </section>}

      {progress && image && !props.panel ? <ImageCropGroup api={api} card={card} entityId={image} errors={errors} tz={props.tz} now={props.now}
        onChange={(crop) => set({ image_crop: crop })} /> : null}

      {progress || ownForm ? null : <section class="group" aria-labelledby="g-map">
        <h2 class="group__label" id="g-map">Map</h2>
        <ul class="list surface">
          <li class="stack">
            <span class="k" id="map-label">Follow</span>
            <div class="combo__row">
              <EntityPicker api={api} entity={tracker ? entities[tracker] ?? null : null} entityId={tracker}
                invalid={Boolean(errors['card.map.tracker_entity'])} labelledBy="map-label" placeholder="None" lead={lead(Icon.pin())}
                onPick={(e) => {
                  onPicked(e);
                  set({ map: { tracker_entity: e.entity_id } });
                }} />
              {tracker ? <button class="icon-btn" type="button" aria-label="Clear map" onClick={() => set({ map: null })}>{Icon.x()}</button> : null}
            </div>
            {tracker && mapKeyMissing ? <p class="combo-note"><b>Add a map key to show maps.</b> Set it under <a href="#/settings">Settings › Map tiles</a>; until then the card shows without a map.</p> : null}
          </li>
        </ul>
        <GroupFoot error={errors['card.map.tracker_entity'] ?? null}>Anything with a location: a device tracker, a person or a zone. The map fits it and home, and steps aside while it has no location.</GroupFoot>
      </section>}
    </>
  );
}
