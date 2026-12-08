// HA entity info the card editor shows (names, states, attribute names), each stamped with when it
// was asked for. A refresh replaces an older copy, picked or not; a pick made after a refresh request
// started is not overwritten by that request's answer.
import type { HaEntity } from './api';

export interface Stamped { readonly entity: HaEntity; readonly at: number }
export type EntityCache = Readonly<Record<string, Stamped>>;

export function mergeNewest(prev: EntityCache, incoming: EntityCache): EntityCache {
  const fresher = Object.entries(incoming).filter(([id, s]) => !prev[id] || s.at >= prev[id].at);
  return { ...prev, ...Object.fromEntries(fresher) };
}

export const entitiesOf = (cache: EntityCache): Readonly<Record<string, HaEntity>> =>
  Object.fromEntries(Object.entries(cache).map(([id, s]) => [id, s.entity]));
