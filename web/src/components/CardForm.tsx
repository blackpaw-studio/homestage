// The Card kind of the source editor: title, layout, fields,
// the highlighted field (info) or the delivery roles, an image.* picture (info) and the entity the map follows.
import type { JSX } from 'preact';
import type { Api, Card, CardLayout, DeliveryRole, HaEntity } from '../api';
import { IMAGE_DOMAIN, MAX_CARD_TITLE, setLayout, setRole } from '../cardForm';
import type { FieldErrors } from '../formRules';
import { GroupFoot } from '../pages/common';
import { CardFields } from './CardFields';
import { EntityPicker } from './EntityPicker';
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
}

const lead = (icon: JSX.Element) => <span class="lead">{icon}</span>;

const ROLE_ROWS: readonly { role: DeliveryRole; label: string; optional: boolean }[] = [
  { role: 'status', label: 'Order status', optional: false },
  { role: 'eta', label: 'Arrival time', optional: false },
  { role: 'origin', label: 'Restaurant', optional: true },
  { role: 'pin', label: 'PIN', optional: true },
];

export function CardForm(props: CardFormProps) {
  const { api, card, errors, entities, mapKeyMissing, onChange, onPicked } = props;
  const set = (patch: Partial<Card>) => onChange({ ...card, ...patch });
  const image = card.image_entity;
  const tracker = card.map?.tracker_entity ?? '';
  const labels = card.fields.map((f, i) => ({ i, label: f.label.trim() })).filter((f) => f.label);
  const delivery = card.layout === 'delivery';
  return (
    <>
      <section class="group" aria-labelledby="g-card">
        <h2 class="group__label" id="g-card">Card</h2>
        <ul class="list surface">
          <li class="stack">
            <span class="label-line"><label class="k" for="card-title">Title</label><span class="count">{card.title.length} / {MAX_CARD_TITLE}</span></span>
            <input class="title-input" id="card-title" type="text" maxlength={MAX_CARD_TITLE} autocomplete="off" placeholder="Dinner is on the way"
              aria-describedby="card-title-msg" aria-invalid={errors['card.title'] ? true : undefined} value={card.title}
              onInput={(e) => set({ title: e.currentTarget.value })} />
          </li>
          <li>
            <label class="k" for="card-layout">Layout</label>
            <select class="select" id="card-layout" value={delivery ? 'delivery' : 'info'}
              onChange={(e) => onChange(setLayout(card, e.currentTarget.value as CardLayout))}>
              <option value="info">Info</option>
              <option value="delivery">Delivery</option>
            </select>
          </li>
        </ul>
        {errors['card.title'] ? <GroupFoot id="card-title-msg" error={errors['card.title']} />
          : <GroupFoot>{delivery ? 'Delivery follows the order through its phases: the countdown, the map, then the PIN at the door.' : 'Info shows the fields, largest first.'}</GroupFoot>}
      </section>

      <CardFields {...props} />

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

      {delivery ? null : <section class="group" aria-labelledby="g-large">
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

      {delivery ? null : <section class="group" aria-labelledby="g-pic">
        <h2 class="group__label" id="g-pic">Picture</h2>
        <ul class="list surface">
          <li class="stack">
            <span class="k" id="pic-label">Image entity</span>
            <div class="combo__row">
              <EntityPicker api={api} entity={image ? entities[image] ?? null : null} entityId={image ?? ''} domain={IMAGE_DOMAIN}
                invalid={Boolean(errors['card.image_entity'])} labelledBy="pic-label" placeholder="None" lead={lead(Icon.photoPlain())} showState={false}
                onPick={(e) => {
                  onPicked(e);
                  set({ image_entity: e.entity_id });
                }} />
              {image ? <button class="icon-btn" type="button" aria-label="Clear image" onClick={() => set({ image_entity: null })}>{Icon.x()}</button> : null}
            </div>
          </li>
        </ul>
        <GroupFoot error={errors['card.image_entity'] ?? null}>An <span class="mono">image.*</span> entity, such as a courier photo. Left off while it has no picture.</GroupFoot>
      </section>}

      <section class="group" aria-labelledby="g-map">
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
      </section>
    </>
  );
}
