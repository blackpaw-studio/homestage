// What the card editor says about a field or the preview, worded like the renderer
// (director/card/format.py): "7:42 PM · in 12 min", "Hidden now: the state is unavailable".
import type { Card, CardLayout, EventCard, HaEntity, Moment } from './api';
import { dayOffset, fmtDay, fmtRange, fmtTime } from './format';

const HIDDEN = new Set(['unknown', 'unavailable']);
const NOW_WINDOW_S = 60;
const SEP = ' · ';
const ISO_WITH_OFFSET = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})$/;

const CODE = /^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$/;

/** A snake_case code reads as text ("in_the_works" -> "In the works"); mirrors the renderer. */
export const humanizeCode = (text: string): string => {
  if (!CODE.test(text)) return text;
  const spaced = text.replaceAll('_', ' ');
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
};

export type FieldShows =
  | { readonly kind: 'empty' }
  | { readonly kind: 'pending' }
  | { readonly kind: 'hidden'; readonly state: string }
  | { readonly kind: 'attribute'; readonly name: string }
  | { readonly kind: 'value'; readonly text: string; readonly note?: 'timestamp' };

function relative(moment: Date, now: Date): string {
  const seconds = (moment.getTime() - now.getTime()) / 1000;
  if (Math.abs(seconds) < NOW_WINDOW_S) return 'now';
  const minutes = Math.floor(Math.abs(seconds) / 60 + 0.5);
  const hours = Math.floor(minutes / 60);
  const mins = minutes % 60;
  const span = [hours ? `${hours} h` : '', mins ? `${mins} min` : ''].filter(Boolean).join(' ');
  return seconds > 0 ? `in ${span}` : `${span} ago`;
}

export const fmtInstant = (moment: Date, now: Date, tz: string): string =>
  `${fmtTime(moment.toISOString(), tz)}${SEP}${relative(moment, now)}`;

export function fieldShows(entity: HaEntity | null, entityId: string, attribute: string | null, now: Date, tz: string): FieldShows {
  if (!entityId.trim()) return { kind: 'empty' };
  if (attribute) return { kind: 'attribute', name: attribute };
  if (!entity) return { kind: 'pending' };
  const text = entity.state.split(/\s+/).filter(Boolean).join(' ');
  if (!text || HIDDEN.has(text)) return { kind: 'hidden', state: text || 'empty' };
  if (ISO_WITH_OFFSET.test(text)) {
    const moment = new Date(text.replace(' ', 'T'));
    if (!Number.isNaN(moment.getTime())) return { kind: 'value', text: fmtInstant(moment, now, tz), note: 'timestamp' };
  }
  return { kind: 'value', text: humanizeCode(text) };
}

export interface ReadoutContext { readonly at: Date; readonly tz: string; readonly mapKeyMissing: boolean }

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** One sentence under the preview: when it was drawn and what the layout holds. */
export function previewReadout(card: Card, ctx: ReadoutContext): string {
  if (card.layout === 'event' && card.event) return `Drawn at ${fmtTime(ctx.at.toISOString(), ctx.tz)}. ${eventReadout(card.event)}`;
  if (card.layout === 'briefing') return `Drawn at ${fmtTime(ctx.at.toISOString(), ctx.tz)}. ${briefingReadout(card)}`;
  if (card.layout === 'progress') return `Live from Home Assistant at ${fmtTime(ctx.at.toISOString(), ctx.tz)}. ${progressReadout(card)}`;
  const parts: string[] = [];
  const keyNote = card.map && ctx.mapKeyMissing ? ' Add a map key in Settings to show maps.' : '';
  if (card.map && !keyNote) parts.push(`Follows ${card.map.tracker_entity} on the map`);
  const large = card.highlight_field === null ? undefined : card.fields[card.highlight_field];
  if (large) parts.push(`${large.label} large`);
  const rest = card.fields.length - (large ? 1 : 0);
  if (rest > 0) parts.push(large ? plural(rest, 'more field', 'more fields') : plural(rest, 'field', 'fields'));
  const body = parts.length ? ` ${parts.join(', ')}.` : '';
  return `Live from Home Assistant at ${fmtTime(ctx.at.toISOString(), ctx.tz)}.${body}${keyNote}`;
}

function briefingReadout(card: Card): string {
  const n = card.briefing?.items.length ?? 0;
  const parts = ['The weather', 'the next three days'];
  return n ? `${parts.join(', ')}, today’s events and ${plural(n, 'Home Assistant item', 'Home Assistant items')}.`
    : `${parts.join(', ')} and today’s events.`;
}

function eventReadout(event: EventCard): string {
  if (event.type === 'new_year') {
    const entity = event.entity ? ` Also celebrates while ${event.entity} is on.` : '';
    return `Counts down to midnight, then shows fireworks.${entity}`;
  }
  const age = event.age != null ? ` turns ${event.age}` : '’s birthday';
  const song = event.player ? ' The song shows while the player is playing.' : '';
  return `${event.name}${age}.${song}`;
}

function progressReadout(card: Card): string {
  const p = card.progress;
  const end = p?.end == null ? undefined : card.fields[p.end];
  if (!p || !end?.label) return 'Pick the end field.';
  const bar = p.start !== null || p.percent !== null ? ' with a bar' : '';
  const details = p.details.length ? `, ${plural(p.details.length, 'detail', 'details')}` : '';
  return `Counts down to ${end.label}${bar}${details}.`;
}

const dayLabel = (iso: string, tz: string) => fmtDay(iso, tz).replace(',', '');

/** "Fri Dec 5 · 6:41 – 7:28 PM · Dashbird delivery"; a moment still going reads "… 6:41 PM – now". */
export function momentLabel(moment: Moment, tz: string): string {
  const { start, end } = moment;
  const day = dayLabel(start, tz);
  const span = end === null ? [day, '·', fmtTime(start, tz), '– now'].join(' ')
    : dayOffset(end, new Date(start), tz) === 0 ? [day, '·', fmtRange(start, end, tz)].join(' ')
      : [day, fmtTime(start, tz), '–', dayLabel(end, tz), fmtTime(end, tz)].join(' ');
  return `${span} · ${moment.rule_name}`;
}

/** The note under a card source's kind. An agenda or briefing card doesn't need Home Assistant. */
export function cardSourceFoot(layout: CardLayout | undefined): string {
  const from = layout === 'agenda' || layout === 'briefing' ? '' : ' from Home Assistant';
  return `A card is drawn by the director${from}. It has no stream URL and no crop.`;
}
