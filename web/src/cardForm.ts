// Pure card-form logic: the draft card, field list edits that keep the highlight and delivery roles on their fields,
// validation mirrored from director/rules.py (Card, CardField, CardMap), and the save payload.
import type { Card, CardField, CardLayout, DeliveryRole, DeliveryRoles } from './api';
import type { FieldErrors } from './formRules';

export const MAX_CARD_TITLE = 60;
export const MAX_CARD_LABEL = 30;
export const MAX_CARD_FIELDS = 8;
export const IMAGE_DOMAIN = 'image';

export const ENTITY_ID = /^[a-z0-9_]+\.[a-z0-9_]+$/;
const ATTRIBUTE = /^[a-z0-9_]{1,64}$/;

export const emptyField = (): CardField => ({ label: '', entity_id: '', attribute: null });

export const emptyCard = (): Card => ({ title: '', fields: [emptyField()], highlight_field: null, image_entity: null, map: null });

/** A row with no label and no entity is a placeholder: never validated, dropped on save. */
export const isBlankField = (f: CardField): boolean => !f.label.trim() && !f.entity_id.trim();

export const addField = (card: Card): Card =>
  card.fields.length >= MAX_CARD_FIELDS ? card : { ...card, fields: [...card.fields, emptyField()] };

export const setField = (card: Card, index: number, patch: Partial<CardField>): Card => ({
  ...card,
  fields: card.fields.map((f, i) => (i === index ? { ...f, ...patch } : f)),
});

export const ROLES: readonly DeliveryRole[] = ['status', 'eta', 'origin', 'pin'];
const REQUIRED_ROLES: readonly DeliveryRole[] = ['status', 'eta'];
const noRoles = (): DeliveryRoles => ({ status: null, eta: null, origin: null, pin: null });

/** Every field index the card points at (highlight and delivery roles) re-pointed by `remap`. */
function remapIndices(card: Card, remap: (i: number) => number | null): Pick<Card, 'highlight_field' | 'delivery'> {
  const h = card.highlight_field;
  const d = card.delivery;
  const roles = d ? Object.fromEntries(ROLES.map((r) => [r, d.roles[r] === null ? null : remap(d.roles[r])])) as DeliveryRoles : null;
  return { highlight_field: h === null ? null : remap(h), ...(d && roles ? { delivery: { ...d, roles } } : {}) };
}

export function removeField(card: Card, index: number): Card {
  const shifted = remapIndices(card, (i) => (i === index ? null : i > index ? i - 1 : i));
  return { ...card, fields: card.fields.filter((_, i) => i !== index), ...shifted };
}

/** Switch the layout. A delivery card has no highlight tile or picture; a new one starts with no roles.
 *  Switching to Info keeps the delivery block on the draft (never saved for Info, see toCardPayload),
 *  so switching back restores its roles and status mapping. */
export function setLayout(card: Card, layout: CardLayout): Card {
  if (layout === 'info') return { ...card, layout: 'info' };
  if (card.layout === 'delivery' && card.delivery) return card;
  const delivery = card.delivery ?? { roles: noRoles(), status_phases: {} };
  return { ...card, layout: 'delivery', delivery, highlight_field: null, image_entity: null };
}

export function setRole(card: Card, role: DeliveryRole, index: number | null): Card {
  const d = card.delivery;
  return d ? { ...card, delivery: { ...d, roles: { ...d.roles, [role]: index } } } : card;
}

/** Where index `i` lands after moving `from` to `to`. */
const movedIndex = (i: number, from: number, to: number): number => {
  if (i === from) return to;
  if (from < i && i <= to) return i - 1;
  if (to <= i && i < from) return i + 1;
  return i;
};

export function moveField(card: Card, from: number, to: number): Card {
  const n = card.fields.length;
  if (from === to || from < 0 || to < 0 || from >= n || to >= n) return card;
  const moving = card.fields[from];
  if (!moving) return card;
  const rest = card.fields.filter((_, i) => i !== from);
  const fields = [...rest.slice(0, to), moving, ...rest.slice(to)];
  return { ...card, fields, ...remapIndices(card, (i) => movedIndex(i, from, to)) };
}

function fieldErrors(f: CardField, i: number): Record<string, string> {
  if (isBlankField(f)) return {};
  const out: Record<string, string> = {};
  const label = f.label.trim();
  if (!label) out[`card.fields.${i}.label`] = 'Give the field a label.';
  else if (label.length > MAX_CARD_LABEL) out[`card.fields.${i}.label`] = `Keep labels to ${MAX_CARD_LABEL} characters.`;
  const entity = f.entity_id.trim();
  if (!entity) out[`card.fields.${i}.entity_id`] = 'Pick an entity.';
  else if (!ENTITY_ID.test(entity)) out[`card.fields.${i}.entity_id`] = 'Use an entity ID like sensor.delivery_eta.';
  if (f.attribute && !ATTRIBUTE.test(f.attribute)) out[`card.fields.${i}.attribute`] = 'That attribute name isn’t valid.';
  return out;
}

/** Keys are the server's paths under the source (`card.title`, `card.fields.0.entity_id`, …). Empty means valid. */
export function validateCard(card: Card): FieldErrors {
  const out: Record<string, string> = {};
  const title = card.title.trim();
  if (!title) out['card.title'] = 'Give the card a title.';
  else if (title.length > MAX_CARD_TITLE) out['card.title'] = `Keep the title to ${MAX_CARD_TITLE} characters.`;
  if (card.fields.length > MAX_CARD_FIELDS) out['card.fields'] = `Up to ${MAX_CARD_FIELDS} fields.`;
  card.fields.forEach((f, i) => Object.assign(out, fieldErrors(f, i)));
  const h = card.highlight_field;
  const highlighted = h === null ? undefined : card.fields[h];
  if (h !== null && (!highlighted || isBlankField(highlighted))) {
    out['card.highlight_field'] = 'Pick one of the fields.';
  }
  if (card.image_entity !== null && (!ENTITY_ID.test(card.image_entity) || !card.image_entity.startsWith(`${IMAGE_DOMAIN}.`))) {
    out['card.image_entity'] = 'Pick an image entity, like image.courier_photo.';
  }
  if (card.map !== null && !ENTITY_ID.test(card.map.tracker_entity)) {
    out['card.map.tracker_entity'] = 'Pick an entity with a location.';
  }
  if (card.layout === 'delivery') Object.assign(out, roleErrors(card));
  return out;
}

const ROLE_NAMES: Readonly<Record<DeliveryRole, string>> = { status: 'order status', eta: 'ETA', origin: 'restaurant', pin: 'PIN' };

function roleErrors(card: Card): Record<string, string> {
  const out: Record<string, string> = {};
  const roles = card.delivery?.roles ?? noRoles();
  for (const role of ROLES) {
    const i = roles[role];
    const f = i === null ? undefined : card.fields[i];
    if (i === null) {
      if (REQUIRED_ROLES.includes(role)) out[`card.delivery.roles.${role}`] = `Pick the ${ROLE_NAMES[role]} field.`;
    } else if (!f || isBlankField(f)) {
      out[`card.delivery.roles.${role}`] = 'Pick one of the fields.';
    }
  }
  return out;
}

/** Trimmed, blank rows dropped, the highlight re-pointed at its field (or null if its row was blank). */
export function toCardPayload(card: Card): Card {
  const kept = card.fields.map((f, i) => ({ f, i })).filter(({ f }) => !isBlankField(f));
  const repointed = remapIndices(card, (old) => {
    const at = kept.findIndex(({ i }) => i === old);
    return at < 0 ? null : at;
  });
  const { layout: _layout, delivery: _delivery, ...base } = card;
  const delivery = card.layout === 'delivery' ? { layout: 'delivery' as const, delivery: repointed.delivery ?? null } : {};
  return {
    ...base,
    title: card.title.trim(),
    fields: kept.map(({ f }) => ({ label: f.label.trim(), entity_id: f.entity_id.trim(), attribute: f.attribute || null })),
    highlight_field: repointed.highlight_field,
    ...delivery,
  };
}

/** The Sources list line for a card, e.g. "Card · 3 fields · picture · map". */
export function cardSummary(card: Card): string {
  const n = card.fields.length;
  const parts = ['Card', n === 1 ? '1 field' : String(n) + ' fields'];
  if (card.image_entity) parts.push('picture');
  if (card.map) parts.push('map');
  return parts.join(' · ');
}

/** Every entity the card reads (fields, picture, map), each once, in form order. */
export function cardEntityIds(card: Card): string[] {
  const ids = [...card.fields.map((f) => f.entity_id.trim()), card.image_entity ?? '', card.map?.tracker_entity ?? ''];
  return [...new Set(ids.filter((id) => ENTITY_ID.test(id)))];
}
