// The League and Team dropdowns of a built-in team: shared by the activity editor and the rule editor.
import { useEffect, useRef, useState } from 'preact/hooks';
import type { Api, SportsTeam } from '../api';
import { SPORTS_LEAGUES, type SportsLeague } from '../activitiesForm';

type Teams = { readonly kind: 'busy' } | { readonly kind: 'ready'; readonly teams: readonly SportsTeam[] } | { readonly kind: 'failed' };

export interface LeagueTeamPickerProps {
  readonly api: Api;
  readonly idPrefix: string;
  readonly league: SportsLeague;
  /** The ESPN team id; null while only a league is chosen. */
  readonly teamId: string | null;
  readonly invalid?: boolean;
  /** `team` is the listed team just picked (its name, for callers that title things after it); absent otherwise. */
  readonly onChange: (league: SportsLeague, teamId: string | null, team?: SportsTeam) => void;
  /** The chosen team once the league's list has loaded (also for a saved choice, not only after a change). Not called
   * while the list loads or if it failed, so the caller keeps what it had; undefined when no listed team is chosen. */
  readonly onTeamResolved?: (team: SportsTeam | undefined) => void;
}

/** The league's teams come from the director (ESPN's list, cached). The saved team stays an option when the list
 * can't be had, so an unrelated edit never drops it. */
export function LeagueTeamPicker({ api, idPrefix, league, teamId, invalid = false, onChange, onTeamResolved }: LeagueTeamPickerProps) {
  const [teams, setTeams] = useState<Teams>({ kind: 'busy' });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const abort = new AbortController();
    setTeams({ kind: 'busy' });
    api.sportsTeams(league, abort.signal).then(
      (list) => { if (!abort.signal.aborted) setTeams({ kind: 'ready', teams: list }); },
      () => { if (!abort.signal.aborted) setTeams({ kind: 'failed' }); },
    );
    return () => abort.abort();
  }, [api, league, attempt]);

  const listed = teams.kind === 'ready' ? teams.teams : [];
  const resolved = useRef(onTeamResolved);
  resolved.current = onTeamResolved;
  useEffect(() => {
    if (teamId === null) resolved.current?.(undefined);
    else if (teams.kind === 'ready') resolved.current?.(teams.teams.find((t) => t.id === teamId));
  }, [teams, teamId]);
  const saved = teamId !== null && !listed.some((t) => t.id === teamId);
  return (
    <>
      <li>
        <label class="k" for={`${idPrefix}-league`}>League</label>
        <span>
          <select class="select" id={`${idPrefix}-league`} value={league}
            onChange={(e) => onChange(e.currentTarget.value as SportsLeague, null)}>
            {SPORTS_LEAGUES.map((l) => <option key={l.id} value={l.id}>{l.label}</option>)}
          </select>
        </span>
      </li>
      <li>
        <label class="k" for={`${idPrefix}-team`}>Team</label>
        <span>
          <select class="select" id={`${idPrefix}-team`} value={teamId ?? ''} disabled={teams.kind === 'busy' && teamId === null}
            aria-invalid={invalid ? 'true' : undefined}
            onChange={(e) => {
              const id = e.currentTarget.value || null;
              onChange(league, id, listed.find((t) => t.id === id));
            }}>
            <option value="" disabled>{teams.kind === 'busy' ? 'Loading teams…' : 'Pick a team'}</option>
            {saved ? <option value={teamId}>{`Team ${teamId}`}</option> : null}
            {listed.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
          </select>
          {teams.kind === 'failed' ? (
            <span class="hint" role="alert">
              {' '}Couldn’t load the team list.{' '}
              <button class="link-btn" type="button" onClick={() => setAttempt(attempt + 1)}>Retry</button>
            </span>
          ) : null}
        </span>
      </li>
    </>
  );
}
