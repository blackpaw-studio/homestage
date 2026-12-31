// Pure briefing-card logic: the unit a browser's region uses, the item rows, their checks (mirrored from
// director/rules.py BriefingCard) and the block a save sends.
import type { BriefingCard, BriefingItem, HaEntity, TemperatureUnit } from './api';
import type { FieldErrors } from './formRules';

export const MAX_BRIEFING_ITEMS = 3;
const MAX_ITEM_LABEL = 30; // director/rules.py MAX_CARD_LABEL
const ENTITY_ID = /^[a-z0-9_]+\.[a-z0-9_]+$/;
const FAHRENHEIT_REGIONS: ReadonlySet<string> = new Set(['AS', 'BS', 'BZ', 'FM', 'GU', 'KY', 'LR', 'MH', 'MP', 'PR', 'PW', 'UM', 'US', 'VI']);

/** °F or °C for a browser language; one with no region takes its likely one ("en" is the US). */
export function unitForLocale(locale: string): TemperatureUnit {
  try {
    const region = new Intl.Locale(locale).maximize().region;
    return region && FAHRENHEIT_REGIONS.has(region) ? 'fahrenheit' : 'celsius';
  } catch {
    return 'celsius'; // not a language tag
  }
}

export const emptyBriefing = (unit: TemperatureUnit = 'fahrenheit'): BriefingCard => ({ temperature_unit: unit, items: [] });

export const addItem = (card: BriefingCard): BriefingCard =>
  card.items.length >= MAX_BRIEFING_ITEMS ? card : { ...card, items: [...card.items, { entity_id: '', label: null }] };

export const removeItem = (card: BriefingCard, index: number): BriefingCard =>
  ({ ...card, items: card.items.filter((_, i) => i !== index) });

const setItem = (card: BriefingCard, index: number, patch: Partial<BriefingItem>): BriefingCard =>
  ({ ...card, items: card.items.map((item, i) => (i === index ? { ...item, ...patch } : item)) });

export const setItemLabel = (card: BriefingCard, index: number, label: string): BriefingCard =>
  setItem(card, index, { label: label || null });

/** The label a newly picked entity starts with: its name, or none when only the ID is known. */
export const defaultLabel = (pick: Pick<HaEntity, 'entity_id' | 'name'>): string | null =>
  pick.name === pick.entity_id ? null : pick.name.slice(0, MAX_ITEM_LABEL).trim() || null;

export function pickItem(card: BriefingCard, index: number, entity: HaEntity): BriefingCard {
  if (card.items[index]?.entity_id === entity.entity_id) return card;
  return setItem(card, index, { entity_id: entity.entity_id, label: defaultLabel(entity) });
}

const isBlankItem = (item: BriefingItem): boolean => !item.entity_id.trim() && !item.label?.trim();

/** Trimmed, empty rows dropped, a blank label sent as null (the server refuses ""). */
export const briefingPayload = (card: BriefingCard): BriefingCard => ({
  temperature_unit: card.temperature_unit,
  items: card.items.filter((item) => !isBlankItem(item))
    .map((item) => ({ entity_id: item.entity_id.trim(), label: item.label?.trim() || null })),
});

export function briefingErrors(card: BriefingCard): FieldErrors {
  const ids = card.items.map((item) => item.entity_id.trim());
  return Object.fromEntries(card.items.flatMap((item, i): [string, string][] => {
    if (isBlankItem(item)) return [];
    const id = ids[i] ?? '';
    const path = `card.briefing.items.${i}`;
    const entity = !id ? 'Pick an entity.'
      : !ENTITY_ID.test(id) ? 'Use an entity ID like sensor.packages.'
        : ids.indexOf(id) !== i ? 'That entity is already listed.' : null;
    const label = (item.label?.trim().length ?? 0) > MAX_ITEM_LABEL ? `Keep labels to ${MAX_ITEM_LABEL} characters.` : null;
    return [
      ...(entity ? [[`${path}.entity_id`, entity] as [string, string]] : []),
      ...(label ? [[`${path}.label`, label] as [string, string]] : []),
    ];
  }));
}
