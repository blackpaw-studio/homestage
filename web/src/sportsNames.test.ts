import { describe, expect, it } from 'vitest';
import type { Api, Rule, SportsTeam } from './api';
import { loadTeamNames, sportsTeamEntities, teamNameIn } from './sportsNames';

const TEAMS: readonly SportsTeam[] = [{ id: '18', name: 'New York Knicks' } as SportsTeam, { id: '2', name: 'Boston Celtics' } as SportsTeam];
const rule = (id: string, trigger: Rule['trigger'], enabled = true): Rule =>
  ({ id, name: id, enabled, source_id: 'camera', trigger, active_hours: null });
const game = (team: string) => rule(team, { type: 'sports', team });
const SUN = rule('sun', { type: 'sun', event: 'sunset', start_offset_min: 0, end_offset_min: 15 });

describe('teamNameIn', () => {
  it('finds a team by its entity id in its league’s list', () => {
    expect(teamNameIn(TEAMS, 'sports.nba_18')).toBe('New York Knicks');
    expect(teamNameIn(TEAMS, 'sports.nba_99')).toBeUndefined();
    expect(teamNameIn(TEAMS, 'sports.nba_')).toBeUndefined();
  });
});

describe('sportsTeamEntities', () => {
  it('lists each distinct sports team once, whatever the rule order and other triggers', () => {
    expect(sportsTeamEntities([game('sports.nba_18'), SUN, game('sports.nhl_10'), game('sports.nba_18')]))
      .toEqual(['sports.nba_18', 'sports.nhl_10']);
  });
});

describe('loadTeamNames', () => {
  const apiOf = (lists: Record<string, readonly SportsTeam[] | Error>, calls: string[] = []) =>
    ({ sportsTeams: async (league: string) => {
      calls.push(league);
      const list = lists[league];
      if (list instanceof Error) throw list;
      return list ?? [];
    } }) as Pick<Api, 'sportsTeams'>;

  it('fetches each league once and maps entity ids to names', async () => {
    const calls: string[] = [];
    const names = await loadTeamNames(apiOf({ nba: TEAMS }, calls), ['sports.nba_18', 'sports.nba_2']);
    expect(names).toEqual({ 'sports.nba_18': 'New York Knicks', 'sports.nba_2': 'Boston Celtics' });
    expect(calls).toEqual(['nba']);
  });

  it('leaves out the teams of a league whose list failed, keeping the others', async () => {
    const names = await loadTeamNames(apiOf({ nba: TEAMS, nhl: new Error('down') }), ['sports.nba_18', 'sports.nhl_10']);
    expect(names).toEqual({ 'sports.nba_18': 'New York Knicks' });
  });

  it('asks for nothing when no rule has a team', async () => {
    const calls: string[] = [];
    expect(await loadTeamNames(apiOf({}, calls), [])).toEqual({});
    expect(calls).toEqual([]);
  });
});
