// Pure card-form logic: the draft card, field list edits that keep the highlight and delivery roles on their fields,
// validation mirrored from director/rules.py (Card, CardField, CardMap), and the save payload.
import type { Card, CardField, CardLayout, DeliveryRole, DeliveryRoles, ProgressRoles, TemperatureUnit } from './api';
import { briefingErrors, briefingPayload, emptyBriefing } from './briefingForm';
import { cropFieldErrors } from './crop/math';
import { emptyEvent, eventErrors, eventPayload, eventPlayerId, eventTitle } from './eventForm';
import type { FieldErrors } from './formRules';
import { validPlayerId } from './haPlayerModel';

export const MAX_CARD_TITLE = 60;
export const MAX_CARD_LABEL = 30;
export const MAX_CARD_FIELDS = 8;
export const MAX_PROGRESS_DETAILS = 3;
/** Entity domains a card's picture may come from: a still image, or a camera (its snapshot, refreshed every few seconds). */
export const IMAGE_DOMAINS = ['image', 'camera'] as const;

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

export type ProgressRole = 'end' | 'start' | 'percent';
const noProgress = (): ProgressRoles => ({ end: null, start: null, percent: null, details: [] });

/** Every field index the card points at (highlight, delivery and progress roles) re-pointed by `remap`;
 *  a progress detail whose field is gone is dropped. */
function remapIndices(card: Card, remap: (i: number) => number | null): Pick<Card, 'highlight_field' | 'delivery' | 'progress'> {
  const h = card.highlight_field;
  const d = card.delivery;
  const p = card.progress;
  const roles = d ? Object.fromEntries(ROLES.map((r) => [r, d.roles[r] === null ? null : remap(d.roles[r])])) as DeliveryRoles : null;
  const pick = (i: number | null) => (i === null ? null : remap(i));
  const progress: ProgressRoles | null = p ? {
    end: pick(p.end),
    start: pick(p.start),
    percent: pick(p.percent),
    details: p.details.map(remap).filter((i): i is number => i !== null),
  } : null;
  return {
    highlight_field: h === null ? null : remap(h),
    ...(d && roles ? { delivery: { ...d, roles } } : {}),
    ...(progress ? { progress } : {}),
  };
}

export function removeField(card: Card, index: number): Card {
  const shifted = remapIndices(card, (i) => (i === index ? null : i > index ? i - 1 : i));
  return { ...card, fields: card.fields.filter((_, i) => i !== index), ...shifted };
}

/** Switch the layout. Delivery cards have no highlight tile or picture, and progress cards no highlight tile or map
 *  (a progress card's picture or camera is its backdrop, so it is kept); a new one starts with no roles. Switching away keeps the other layouts' blocks on the draft (never saved for
 *  another layout, see toCardPayload), so switching back restores their roles. */
export function setLayout(card: Card, layout: CardLayout, unit: TemperatureUnit = 'fahrenheit'): Card {
  if (layout === 'briefing') return { ...card, layout, briefing: card.briefing ?? emptyBriefing(unit) };
  if (layout === 'info' || layout === 'agenda') return { ...card, layout };
  if (layout === 'event') return { ...card, layout, event: card.event ?? emptyEvent() };
  if (layout === 'delivery') {
    if (card.layout === 'delivery' && card.delivery) return card;
    const delivery = card.delivery ?? { roles: noRoles(), status_phases: {} };
    return { ...card, ...noCrop(card), layout: 'delivery', delivery, highlight_field: null, image_entity: null };
  }
  if (card.layout === 'progress' && card.progress) return card;
  return { ...card, layout: 'progress', progress: card.progress ?? noProgress(), highlight_field: null, map: null };
}

/** Pick (or clear) the card's picture. A crop belongs to one picture, so a different entity or none drops it. */
export function setImage(card: Card, entityId: string | null): Card {
  return entityId === card.image_entity ? card : { ...card, ...noCrop(card), image_entity: entityId };
}

/** Clears a held crop but leaves a card that never had one alone, so picking a picture is one unsaved change. */
const noCrop = (card: Card): Pick<Card, 'image_crop'> | Record<string, never> => (card.image_crop ? { image_crop: null } : {});

export function setRole(card: Card, role: DeliveryRole, index: number | null): Card {
  const d = card.delivery;
  return d ? { ...card, delivery: { ...d, roles: { ...d.roles, [role]: index } } } : card;
}

export function setProgressRole(card: Card, role: ProgressRole, index: number | null): Card {
  const p = card.progress;
  return p ? { ...card, progress: { ...p, [role]: index } } : card;
}

/** Append a detail: at most MAX_PROGRESS_DETAILS, never a field twice. */
export function addDetail(card: Card, index: number): Card {
  const p = card.progress;
  if (!p || index < 0 || p.details.length >= MAX_PROGRESS_DETAILS || p.details.includes(index)) return card;
  return { ...card, progress: { ...p, details: [...p.details, index] } };
}

/** Point detail `position` at another field; a field that is already a detail is refused. */
export function setProgressDetail(card: Card, position: number, index: number): Card {
  const p = card.progress;
  if (!p || position < 0 || position >= p.details.length || p.details.some((d, i) => d === index && i !== position)) return card;
  return { ...card, progress: { ...p, details: p.details.map((d, i) => (i === position ? index : d)) } };
}

export function removeDetail(card: Card, position: number): Card {
  const p = card.progress;
  return p ? { ...card, progress: { ...p, details: p.details.filter((_, i) => i !== position) } } : card;
}

export function moveDetail(card: Card, from: number, to: number): Card {
  const p = card.progress;
  const n = p?.details.length ?? 0;
  if (!p || from === to || from < 0 || to < 0 || from >= n || to >= n) return card;
  const moving = p.details[from];
  if (moving === undefined) return card;
  const rest = p.details.filter((_, i) => i !== from);
  return { ...card, progress: { ...p, details: [...rest.slice(0, to), moving, ...rest.slice(to)] } };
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
  if (card.layout === 'event') return eventErrors(card.event ?? emptyEvent()); // its title is made from the name
  const out: Record<string, string> = {};
  const title = card.title.trim();
  if (!title) out['card.title'] = 'Give the card a title.';
  else if (title.length > MAX_CARD_TITLE) out['card.title'] = `Keep the title to ${MAX_CARD_TITLE} characters.`;
  if (card.layout === 'agenda') return out; // it reads the calendars in the settings, not fields of its own
  if (card.layout === 'briefing') return { ...out, ...briefingErrors(card.briefing ?? emptyBriefing()) };
  if (card.fields.length > MAX_CARD_FIELDS) out['card.fields'] = `Up to ${MAX_CARD_FIELDS} fields.`;
  card.fields.forEach((f, i) => Object.assign(out, fieldErrors(f, i)));
  const h = card.highlight_field;
  const highlighted = h === null ? undefined : card.fields[h];
  if (h !== null && (!highlighted || isBlankField(highlighted))) {
    out['card.highlight_field'] = 'Pick one of the fields.';
  }
  if (card.image_entity !== null && !(ENTITY_ID.test(card.image_entity) && IMAGE_DOMAINS.some((d) => card.image_entity?.startsWith(`${d}.`)))) {
    out['card.image_entity'] = 'Pick an image or camera entity.';
  }
  if (cropApplies(card) && card.image_crop) Object.assign(out, cropFieldErrors(card.image_crop, 'card.image_crop'));
  if (card.map !== null && !ENTITY_ID.test(card.map.tracker_entity)) {
    out['card.map.tracker_entity'] = 'Pick an entity with a location.';
  }
  if (card.layout === 'delivery') Object.assign(out, roleErrors(card));
  if (card.layout === 'progress') Object.assign(out, progressErrors(card));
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

const usable = (card: Card, i: number | null): boolean => {
  const f = i === null ? undefined : card.fields[i];
  return f !== undefined && !isBlankField(f);
};

function progressErrors(card: Card): Record<string, string> {
  const out: Record<string, string> = {};
  const p = card.progress ?? noProgress();
  if (p.end === null) out['card.progress.end'] = 'Pick the end field.';
  else if (!usable(card, p.end)) out['card.progress.end'] = 'Pick one of the fields.';
  for (const role of ['start', 'percent'] as const) {
    if (p[role] !== null && !usable(card, p[role])) out[`card.progress.${role}`] = 'Pick one of the fields.';
  }
  p.details.forEach((i, n) => {
    if (!usable(card, i)) out[`card.progress.details.${n}`] = 'Pick one of the fields.';
    else if (p.details.indexOf(i) !== n) out[`card.progress.details.${n}`] = 'That field is already a detail.';
  });
  return out;
}

/** Only a progress card with a picture is cropped; on any other draft a held crop is never checked or sent. */
export const cropApplies = (card: Card): boolean => card.layout === 'progress' && card.image_entity !== null;

/** Trimmed, blank rows dropped, the roles re-pointed at their fields (or null if a row was blank). Only the
 *  active layout's block is sent; an info card keeps the shape it had before layouts existed. */
export function toCardPayload(card: Card): Card {
  if (card.layout === 'agenda') {
    return { title: card.title.trim(), fields: [], highlight_field: null, image_entity: null, map: null, layout: 'agenda' };
  }
  if (card.layout === 'event') return eventPayload(card.event ?? emptyEvent());
  if (card.layout === 'briefing') {
    return {
      title: card.title.trim(), fields: [], highlight_field: null, image_entity: null, map: null, layout: 'briefing',
      briefing: briefingPayload(card.briefing ?? emptyBriefing()),
    };
  }
  const kept = card.fields.map((f, i) => ({ f, i })).filter(({ f }) => !isBlankField(f));
  const repointed = remapIndices(card, (old) => {
    const at = kept.findIndex(({ i }) => i === old);
    return at < 0 ? null : at;
  });
  const { layout: _layout, briefing: _briefing, delivery: _delivery, progress: _progress, event: _event, image_crop: _crop, ...base } = card;
  const layoutBlock =
    card.layout === 'delivery' ? { layout: 'delivery' as const, delivery: repointed.delivery ?? null }
      : card.layout === 'progress' ? { layout: 'progress' as const, progress: repointed.progress ?? null }
        : {};
  return {
    ...base,
    title: card.title.trim(),
    fields: kept.map(({ f }) => ({ label: f.label.trim(), entity_id: f.entity_id.trim(), attribute: f.attribute || null })),
    highlight_field: repointed.highlight_field,
    ...(cropApplies(card) && card.image_crop ? { image_crop: card.image_crop } : {}),
    ...layoutBlock,
  };
}

/** The Sources list line for a card, e.g. "Card · 3 fields · picture · map". */
export function cardSummary(card: Card): string {
  if (card.layout === 'agenda') return 'Agenda';
  if (card.layout === 'briefing') return 'Morning briefing';
  if (card.layout === 'event') return card.event ? `Event · ${eventTitle(card.event)}` : 'Event';
  const n = card.fields.length;
  const parts = ['Card', n === 1 ? '1 field' : String(n) + ' fields'];
  if (card.image_entity) parts.push('picture');
  if (card.map) parts.push('map');
  return parts.join(' · ');
}

/** Every entity the card reads (fields, picture, map), each once, in form order. */
export function cardEntityIds(card: Card): string[] {
  if (card.layout === 'agenda') return [];
  if (card.layout === 'briefing') {
    return [...new Set((card.briefing?.items ?? []).map((i) => i.entity_id.trim()).filter((id) => ENTITY_ID.test(id)))];
  }
  if (card.layout === 'event') {
    if (card.event?.type === 'new_year') {
      const entity = card.event.entity ?? '';
      return ENTITY_ID.test(entity) ? [entity] : [];
    }
    const player = card.event ? eventPlayerId(card.event) : '';
    return validPlayerId(player) ? [player] : [];
  }
  const ids = [...card.fields.map((f) => f.entity_id.trim()), card.image_entity ?? '', card.map?.tracker_entity ?? ''];
  return [...new Set(ids.filter((id) => ENTITY_ID.test(id)))];
}
