// The card topics' parts: their entity roles, preset states and the cards they build. Pure; gallery.ts turns them
// into recipes (the source, the rule and where the rule goes).
import type { Card, CardField, DeliveryPhase, Expiry } from './api';
import { MAX_CARD_LABEL, MAX_CARD_TITLE } from './cardForm';
import type { EntityInput, EntityPick, GalleryInputs } from './gallery';

/** What each order status means on the delivery card. */
export const DELIVERY_PHASES: Readonly<Record<string, DeliveryPhase>> = {
  in_the_works: 'preparing', confirmed: 'preparing', heading_to_store: 'preparing', picking_up_order: 'picking_up',
  out_for_delivery: 'on_the_way', arriving_soon: 'nearby', dropoff_arrived: 'at_door',
};
/** The order is on its way: the delivery rule plays the card in these states. */
export const DELIVERY_STATES: readonly string[] = ['picking_up_order', 'out_for_delivery', 'arriving_soon', 'dropoff_arrived'];
/** The job is running: the progress rule rotates the card in while the status is one of these. */
export const PROGRESS_STATES: readonly string[] = ['prepare', 'running', 'pause', 'printing', 'run'];

const sensor = (key: string, label: string, noun: string, prefill: readonly string[], optional = false): EntityInput =>
  ({ key, label, noun, domains: ['sensor'], prefill, ...(optional ? { optional: true as const } : {}) });

export const DELIVERY_ROLES: readonly EntityInput[] = [
  { ...sensor('status', 'Order status', 'an order status sensor', ['order_status', 'status']), anchor: true },
  sensor('eta', 'Arrives', 'an arrival time sensor', ['eta', 'eta_window_end', 'estimated_arrival']),
  sensor('origin', 'From', 'the restaurant or store', ['restaurant', 'store', 'merchant'], true),
  sensor('pin', 'PIN', 'a PIN sensor', ['dropoff_pin', 'pin'], true),
  { key: 'courier', label: 'Courier location', noun: 'a courier tracker', domains: ['device_tracker'], optional: true, prefill: ['device_tracker.courier'] },
];

export const DETAIL_KEYS = ['detail1', 'detail2', 'detail3'] as const;

export const PROGRESS_ROLES: readonly EntityInput[] = [
  { ...sensor('status', 'Status', 'a status sensor', ['print_status', 'status', 'run_state', 'operation_state']), anchor: true },
  sensor('end', 'Ends', 'an end time sensor', ['end_time', 'finish_time', 'remaining_time']),
  sensor('start', 'Started', 'a start time sensor', ['start_time'], true),
  sensor('percent', 'Progress', 'a progress sensor', ['print_progress', 'progress'], true),
  sensor('detail1', 'Detail 1', 'a detail', ['task_name'], true),
  sensor('detail2', 'Detail 2', 'a detail', ['current_stage'], true),
  sensor('detail3', 'Detail 3', 'a detail', [], true),
  { key: 'backdrop', label: 'Backdrop', noun: 'a camera or picture', domains: ['camera', 'image'], optional: true,
    prefill: ['camera.camera', 'image.cover_image'] },
];

/** Values the entity can take, when it says; all of them otherwise. */
export const withinOptions = (values: readonly string[], options: readonly string[] | undefined): readonly string[] =>
  options === undefined ? values : values.filter((v) => options.includes(v));

const STATUS_TAIL = /\s*\b(?:order|print)\s+status\s*$/i;

/** "Food order status" → "Food"; a name without that tail, or with nothing before it, gives `fallback`. */
export function cardName(anchor: EntityPick, fallback: string): string {
  const stripped = anchor.name.replace(STATUS_TAIL, '').trim();
  return stripped !== '' && stripped !== anchor.name.trim() ? stripped : fallback;
}

const pickOf = (i: GalleryInputs, key: string): EntityPick | null => i.entities[key] ?? null;
const field = (label: string, pick: EntityPick): CardField =>
  ({ label: label.slice(0, MAX_CARD_LABEL), entity_id: pick.entity_id, attribute: null });

/** The picked roles as fields, and each role's index among them (null when not picked). */
function fieldsFor(i: GalleryInputs, roles: ReadonlyArray<readonly [string, string | null]>) {
  const picked = roles.flatMap(([key, label]) => {
    const pick = pickOf(i, key);
    return pick ? [{ key, field: field(label ?? pick.name, pick) }] : [];
  });
  const at = (key: string): number | null => {
    const n = picked.findIndex((p) => p.key === key);
    return n < 0 ? null : n;
  };
  return { fields: picked.map((p) => p.field), at };
}

const base = (title: string): Pick<Card, 'title' | 'highlight_field'> => ({ title: title.slice(0, MAX_CARD_TITLE), highlight_field: null });

export function deliveryCard(title: string, i: GalleryInputs): Card {
  const { fields, at } = fieldsFor(i, [['status', 'Status'], ['eta', 'Arrives'], ['origin', 'From'], ['pin', 'PIN']]);
  const options = pickOf(i, 'status')?.options;
  const phases = Object.fromEntries(Object.entries(DELIVERY_PHASES).filter(([state]) => withinOptions([state], options).length > 0));
  const courier = pickOf(i, 'courier');
  return {
    ...base(title), fields,
    image_entity: null, // the delivery layout draws no picture
    map: courier ? { tracker_entity: courier.entity_id } : null,
    layout: 'delivery',
    delivery: { roles: { status: at('status') ?? 0, eta: at('eta') ?? 1, origin: at('origin'), pin: at('pin') }, status_phases: phases },
  };
}

/** The delivery rule ends this long after the ETA the card shows: couriers who never mark the order delivered. */
export const DELIVERY_EXPIRY_MIN = 5;

/** The card's ETA entity (the same one its `eta` role points at) plus the grace period; null when none is picked. */
export function deliveryExpiry(i: GalleryInputs): Expiry | null {
  const eta = pickOf(i, 'eta');
  return eta ? { entity: eta.entity_id, attribute: null, after_min: DELIVERY_EXPIRY_MIN } : null;
}

export function progressCard(title: string, i: GalleryInputs): Card {
  const { fields, at } = fieldsFor(i, [['end', 'Ends'], ['start', 'Started'], ['percent', 'Progress'], ...DETAIL_KEYS.map((k) => [k, null] as const)]);
  const details = DETAIL_KEYS.flatMap((k) => at(k) ?? []);
  return {
    ...base(title), fields,
    image_entity: pickOf(i, 'backdrop')?.entity_id ?? null,
    map: null,
    layout: 'progress',
    progress: { end: at('end') ?? 0, start: at('start'), percent: at('percent'), details },
  };
}
