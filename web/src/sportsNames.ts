// Team names for sports rules: a trigger holds only the `sports.<league>_<id>` entity, so the name comes from the
// league's team list (GET /api/sports/teams, which the director caches).
import type { Api, Rule, SportsTeam } from './api';
import { parseSportsEntity } from './activitiesForm';

export type TeamNames = Readonly<Record<string, string>>;

export const teamNameIn = (teams: readonly SportsTeam[], entity: string): string | undefined => {
  const teamId = parseSportsEntity(entity)?.teamId;
  return teamId == null ? undefined : teams.find((t) => t.id === teamId)?.name;
};

/** Each distinct built-in team that a rule's sports trigger names, in rule order. */
export const sportsTeamEntities = (rules: readonly Rule[]): string[] =>
  [...new Set(rules.flatMap((r) => (r.trigger.type === 'sports' ? [r.trigger.team] : [])))];

/** Entity id to name for `entities`, one list request per league. A league whose list can't be had is left out, so
 * its teams read by league and id instead. */
export async function loadTeamNames(
  api: Pick<Api, 'sportsTeams'>, entities: readonly string[], signal?: AbortSignal,
): Promise<TeamNames> {
  const byLeague = new Map<string, string[]>();
  for (const entity of entities) {
    const league = parseSportsEntity(entity)?.league;
    if (league !== undefined) byLeague.set(league, [...(byLeague.get(league) ?? []), entity]);
  }
  const lists = await Promise.all([...byLeague].map(async ([league, wanted]) => {
    try {
      const teams = await api.sportsTeams(league, signal);
      return wanted.flatMap((entity) => {
        const name = teamNameIn(teams, entity);
        return name === undefined ? [] : [[entity, name] as const];
      });
    } catch {
      return [];
    }
  }));
  return Object.fromEntries(lists.flat());
}
