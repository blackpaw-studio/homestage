// Entity search across several HA domains. The server filters on one domain at a time, so a picker that takes more
// than one (a card's picture: image.* or camera.*) asks once per domain and merges the answers.
import type { HaEntity } from './api';

/** The matches of every domain in order, an entity found twice kept once. No domains: one unfiltered search. */
export async function searchDomains(
  search: (domain: string | undefined) => Promise<readonly HaEntity[]>,
  domains: readonly string[],
): Promise<HaEntity[]> {
  if (domains.length === 0) return [...(await search(undefined))];
  const seen = new Set<string>();
  return (await Promise.all(domains.map((d) => search(d)))).flat().filter((e) => !seen.has(e.entity_id) && seen.add(e.entity_id));
}
