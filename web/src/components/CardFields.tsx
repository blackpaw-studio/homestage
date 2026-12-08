// The card editor's Fields group: one block per field with a label,
// the HA entity picker, a State/attribute select, and what the HomeView shows for it right now.
// Reorder with the arrows or by dragging the grip; the highlight follows its field.
import { useState } from 'preact/hooks';
import type { Api, Card, CardField, HaEntity } from '../api';
import { MAX_CARD_FIELDS, MAX_CARD_LABEL, addField, moveField, removeField, setField } from '../cardForm';
import { fieldShows } from '../cardText';
import type { FieldErrors } from '../formRules';
import { EntityPicker } from './EntityPicker';
import { Icon } from './ui';

export interface CardFieldsProps {
  readonly api: Api;
  readonly card: Card;
  readonly errors: FieldErrors;
  readonly entities: Readonly<Record<string, HaEntity>>;
  readonly now: Date;
  readonly tz: string;
  readonly onChange: (card: Card) => void;
  readonly onPicked: (entity: HaEntity) => void;
}

function Shows({ field, entity, now, tz }: { readonly field: CardField; readonly entity: HaEntity | null; readonly now: Date; readonly tz: string }) {
  const shows = fieldShows(entity, field.entity_id, field.attribute, now, tz);
  switch (shows.kind) {
    case 'empty': return <p class="field__shows is-hidden">Pick an entity to see its value.</p>;
    case 'pending': return <p class="field__shows is-hidden">Shows its state once Home Assistant reports it.</p>;
    case 'hidden': return <p class="field__shows is-hidden">Hidden now: the state is <span class="mono">{shows.state}</span></p>;
    case 'attribute': return <p class="field__shows">Shows its <span class="mono">{shows.name}</span> attribute</p>;
    case 'value': return <p class="field__shows">Shows <b>{shows.text}</b>{shows.note ? <span class="mono">· {shows.note}</span> : null}</p>;
  }
}

interface RowProps extends Omit<CardFieldsProps, 'errors'> {
  readonly index: number;
  readonly errors: FieldErrors;
  readonly armed: boolean;
  readonly onArm: (armed: boolean) => void;
}

function FieldRow({ api, card, index: i, errors, entities, now, tz, onChange, onPicked, armed, onArm }: RowProps) {
  const field = card.fields[i];
  if (!field) return null;
  const entity = entities[field.entity_id] ?? null;
  const attributes = (entity?.attributes ?? []).filter((a) => a !== field.attribute);
  const err = (k: string) => errors[`card.fields.${i}.${k}`];
  const labelId = `field-${i}-label`;
  const set = (patch: Partial<CardField>) => onChange(setField(card, i, patch));
  const message = [err('label'), err('entity_id'), err('attribute')].filter(Boolean).join(' ');
  return (
    <li
      class={field.entity_id ? undefined : 'is-empty'}
      draggable={armed}
      onDragStart={(e) => e.dataTransfer?.setData('text/plain', String(i))}
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault();
        const from = Number(e.dataTransfer?.getData('text/plain'));
        if (Number.isInteger(from)) onChange(moveField(card, from, i));
        onArm(false);
      }}
      onDragEnd={() => onArm(false)}
    >
      <span class="grip" aria-hidden="true" title="Drag to reorder" onPointerDown={() => onArm(true)} onPointerUp={() => onArm(false)}>{Icon.grip()}</span>
      <div class="field__head">
        <input class="text" type="text" maxlength={MAX_CARD_LABEL} placeholder="Label" id={labelId} aria-label={`Label of field ${i + 1}`}
          value={field.label} aria-invalid={err('label') ? true : undefined} onInput={(e) => set({ label: e.currentTarget.value })} />
        {card.highlight_field === i ? <span class="tag tag--large">Large</span> : null}
        <span class="reorder">
          <button class="icon-btn" type="button" aria-label={`Move field ${i + 1} up`} disabled={i === 0} onClick={() => onChange(moveField(card, i, i - 1))}>{Icon.up()}</button>
          <button class="icon-btn" type="button" aria-label={`Move field ${i + 1} down`} disabled={i === card.fields.length - 1} onClick={() => onChange(moveField(card, i, i + 1))}>{Icon.down()}</button>
          <button class="icon-btn icon-btn--danger" type="button" aria-label={`Remove field ${i + 1}`} onClick={() => onChange(removeField(card, i))}>{Icon.trash()}</button>
        </span>
      </div>
      <div class="field__src">
        <EntityPicker api={api} entity={entity} entityId={field.entity_id} invalid={Boolean(err('entity_id'))} labelledBy={labelId}
          placeholder="Choose an entity"
          onPick={(e) => {
            onPicked(e);
            set({ entity_id: e.entity_id, attribute: null });
          }} />
        <select class="select" aria-label={`Value of field ${i + 1}`} disabled={!field.entity_id} aria-invalid={err('attribute') ? true : undefined}
          value={field.attribute ?? ''} onChange={(e) => set({ attribute: e.currentTarget.value || null })}>
          <option value="">State</option>
          {field.attribute || attributes.length ? (
            <optgroup label="Attributes">
              {field.attribute ? <option value={field.attribute}>{field.attribute}</option> : null}
              {attributes.map((a) => <option key={a} value={a}>{a}</option>)}
            </optgroup>
          ) : null}
        </select>
      </div>
      {message ? <p class="field__shows error">{Icon.alert()}<span>{message}</span></p> : <Shows field={field} entity={entity} now={now} tz={tz} />}
    </li>
  );
}

export function CardFields(props: CardFieldsProps) {
  const { card, onChange, errors } = props;
  const [armed, setArmed] = useState<number | null>(null);
  const full = card.fields.length >= MAX_CARD_FIELDS;
  return (
    <section class="group" aria-labelledby="g-fields">
      <h2 class="group__label" id="g-fields">Fields</h2>
      <div class="surface" style={{ borderRadius: 'var(--r-card)' }}>
        <ul class="fields" aria-labelledby="g-fields">
          {card.fields.map((_, i) => (
            <FieldRow key={i} {...props} index={i} errors={errors} armed={armed === i} onArm={(on) => setArmed(on ? i : null)} />
          ))}
        </ul>
        <div class="fields-foot">
          <button class="btn btn--small" type="button" disabled={full} onClick={() => onChange(addField(card))}>{Icon.plus()}Add field</button>
          <span>{full ? `You’ve reached ${MAX_CARD_FIELDS} fields.` : `${card.fields.length} of ${MAX_CARD_FIELDS} fields`}</span>
        </div>
      </div>
      <p class={`group__foot${errors['card.fields'] ? ' error' : ''}`}>
        {errors['card.fields'] ?? 'Shown in this order. A field is left off the HomeView while its value is unknown, unavailable or empty. Times show as “7:42 PM · in 12 min”.'}
      </p>
    </section>
  );
}
