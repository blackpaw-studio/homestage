// The card editor's briefing groups: the temperature unit, and up to three Home Assistant items, each an entity
// and an optional label. Wiring only; the logic is in briefingForm.ts.
import type { Api, BriefingCard, HaEntity, TemperatureUnit } from '../api';
import { MAX_BRIEFING_ITEMS, addItem, pickItem, removeItem, setItemLabel } from '../briefingForm';
import { MAX_CARD_LABEL } from '../cardForm';
import type { FieldErrors } from '../formRules';
import { GroupFoot } from '../pages/common';
import { EntityPicker } from './EntityPicker';
import { Icon } from './ui';
import { WeatherDataCredit } from './WeatherGroup';

export interface BriefingFieldsProps {
  readonly api: Api;
  readonly briefing: BriefingCard;
  readonly errors: FieldErrors;
  readonly entities: Readonly<Record<string, HaEntity>>;
  readonly onChange: (briefing: BriefingCard) => void;
  readonly onPicked: (entity: HaEntity) => void;
}

export function BriefingFields({ api, briefing, errors, entities, onChange, onPicked }: BriefingFieldsProps) {
  const message = Object.entries(errors).find(([k]) => k.startsWith('card.briefing'))?.[1] ?? null;
  return (
    <>
      <section class="group" aria-labelledby="g-temp">
        <h2 class="group__label" id="g-temp">Weather</h2>
        <ul class="list surface">
          <li>
            <label class="k" for="briefing-unit">Temperature</label>
            <select class="select" id="briefing-unit" value={briefing.temperature_unit}
              onChange={(e) => onChange({ ...briefing, temperature_unit: e.currentTarget.value as TemperatureUnit })}>
              <option value="fahrenheit">°F</option>
              <option value="celsius">°C</option>
            </select>
          </li>
        </ul>
        <GroupFoot>For the location in <a href="#/settings">Settings</a>. <WeatherDataCredit /></GroupFoot>
      </section>

      <section class="group" aria-labelledby="g-items">
        <h2 class="group__label" id="g-items">Home Assistant items</h2>
        <ul class="list surface">
          {briefing.items.map((item, i) => {
            const labelId = `briefing-item-${i}`;
            const path = `card.briefing.items.${i}`;
            return (
              <li class="stack" key={i}>
                <span class="label-line">
                  <span class="k" id={labelId}>Item {i + 1}</span>
                  <button class="icon-btn icon-btn--danger" type="button" aria-label={`Remove item ${i + 1}`}
                    onClick={() => onChange(removeItem(briefing, i))}>{Icon.trash()}</button>
                </span>
                <EntityPicker api={api} entity={entities[item.entity_id] ?? null} entityId={item.entity_id} labelledBy={labelId}
                  invalid={Boolean(errors[`${path}.entity_id`])} placeholder="Choose an entity"
                  onPick={(e) => {
                    onPicked(e);
                    onChange(pickItem(briefing, i, e));
                  }} />
                <input class="title-input" type="text" maxlength={MAX_CARD_LABEL} placeholder="No label: the value shows alone"
                  aria-label={`Label of item ${i + 1}`} aria-invalid={errors[`${path}.label`] ? true : undefined} value={item.label ?? ''}
                  onInput={(e) => onChange(setItemLabel(briefing, i, e.currentTarget.value))} />
              </li>
            );
          })}
          <li>
            <button class="btn btn--small" type="button" disabled={briefing.items.length >= MAX_BRIEFING_ITEMS}
              onClick={() => onChange(addItem(briefing))}>{Icon.plus()}Add item</button>
          </li>
        </ul>
        <GroupFoot error={message}>Up to {MAX_BRIEFING_ITEMS}. An item is left off while its value is unknown or unavailable.</GroupFoot>
      </section>
    </>
  );
}
