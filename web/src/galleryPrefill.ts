// Prefill from siblings: once a topic's anchor (status) entity is picked, the other roles take the entities that share
// its object-id prefix, e.g. sensor.food_order_status → sensor.food_eta. Pure; TopicPage runs the searches.
import type { HaEntity } from './api';
import type { EntityInput, EntityPick, GalleryInputs } from './gallery';

export interface PrefillSearch { readonly domain: string; readonly q: string }

const objectId = (entityId: string): string => entityId.slice(entityId.indexOf('.') + 1);
const domainOf = (entityId: string): string => entityId.slice(0, entityId.indexOf('.'));

/** The anchor's object id less its longest matching status suffix; null when none matches or nothing is left. */
export function prefixOf(anchorId: string, statusSuffixes: readonly string[]): string | null {
  const id = objectId(anchorId);
  const suffix = [...statusSuffixes].sort((a, b) => b.length - a.length).find((s) => s !== '' && id.endsWith(s));
  if (suffix === undefined || id.length === suffix.length) return null;
  return id.slice(0, id.length - suffix.length);
}

/** The entity ids a role would take, in preference order. */
export function candidatesFor(input: EntityInput, prefix: string): readonly string[] {
  return (input.prefill ?? []).flatMap((entry) => {
    const dot = entry.indexOf('.');
    if (dot < 0) return input.domains.map((d) => `${d}.${prefix}${entry}`);
    const domain = entry.slice(0, dot);
    return input.domains.includes(domain) ? [`${domain}.${prefix}${entry.slice(dot + 1)}`] : [];
  });
}

/** One search per candidate, by its full object id in its domain: a search by the bare prefix is capped (50 by id) and
 * misses siblings on a device with many entities. */
export function searchPlan(inputs: readonly EntityInput[], prefix: string): readonly PrefillSearch[] {
  const ids = [...new Set(inputs.filter((e) => !e.anchor).flatMap((e) => candidatesFor(e, prefix)))];
  return ids.map((id) => ({ domain: domainOf(id), q: objectId(id) }));
}

/** Runs the search plan; every search must succeed, or the caller fills nothing. */
export async function findSiblings(
  search: (q: string, domain: string) => Promise<readonly HaEntity[]>, inputs: readonly EntityInput[], prefix: string,
): Promise<readonly HaEntity[]> {
  const lists = await Promise.all(searchPlan(inputs, prefix).map((s) => search(s.q, s.domain)));
  return lists.flat();
}

const pickOf = (e: HaEntity): EntityPick =>
  e.options === undefined ? { entity_id: e.entity_id, name: e.name } : { entity_id: e.entity_id, name: e.name, options: e.options };

/** The entities with each empty, untouched, non-anchor role filled by its first sibling in `found`. */
export function applyPrefill(
  entities: GalleryInputs['entities'], inputs: readonly EntityInput[], prefix: string,
  found: readonly HaEntity[], touched: ReadonlySet<string>,
): GalleryInputs['entities'] {
  if (prefix === '') return { ...entities };
  const byId = new Map(found.map((e) => [e.entity_id, e]));
  const fills = inputs.flatMap((input): Array<[string, EntityPick]> => {
    if (input.anchor || touched.has(input.key) || entities[input.key] != null) return [];
    const hit = candidatesFor(input, prefix).map((id) => byId.get(id)).find((e) => e !== undefined);
    return hit ? [[input.key, pickOf(hit)]] : [];
  });
  return { ...entities, ...Object.fromEntries(fills) };
}

/** The entities less what prefill put there: an untouched non-anchor role holds a prefilled value, so a new anchor
 * starts its roles afresh while the anchor and every manual pick (a clear included) stay. */
export function withoutPrefill(
  entities: GalleryInputs['entities'], inputs: readonly EntityInput[], touched: ReadonlySet<string>,
): GalleryInputs['entities'] {
  const prefilled = new Set(inputs.filter((e) => !e.anchor && !touched.has(e.key)).map((e) => e.key));
  return Object.fromEntries(Object.entries(entities).filter(([key]) => !prefilled.has(key)));
}
