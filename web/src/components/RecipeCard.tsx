// One gallery recipe: what it does, its one or two inline inputs behind a "Set up" toggle, and an Add button, or
// the reason it can't be added. Styling and wiring, so a TDD exception; the logic is in gallery.ts.
import { useEffect, useId, useRef, useState } from 'preact/hooks';
import type { Api, PlayerKey, RulesSettings } from '../api';
import { SPORTS_LEAGUES, type SportsLeague } from '../activitiesForm';
import {
  blockedReason, defaultSource, initialInputs, type GalleryContext, type GalleryInputs, type Recipe, type TeamPick,
} from '../gallery';
import { LeagueTeamPicker } from './LeagueTeamPicker';
import { Icon } from './ui';

type IconName = keyof typeof Icon;
const RECIPE_ICON: Readonly<Record<string, IconName>> = {
  'team-games': 'ball', rain: 'cloudRain', alerts: 'alert', 'now-playing': 'nowPlaying',
  'rain-near': 'cloudRain', 'golden-hour': 'sun', 'weekday-mornings': 'calendar', 'team-live': 'ball',
};

export interface PlayerOption {
  readonly key: PlayerKey;
  readonly label: string;
  readonly group: 'Apple TV' | 'Home Assistant';
}

/** A select's value for a player: which backend, then its id. */
export const playerValue = (k: PlayerKey): string => (k.device_id !== undefined ? `atv:${k.device_id}` : `ha:${k.entity_id}`);

export interface RecipeCardProps {
  readonly api: Api;
  readonly recipe: Recipe;
  readonly settings: RulesSettings;
  readonly ctx: GalleryContext;
  readonly players: readonly PlayerOption[];
  /** Saved in this sheet already (a repeatable recipe says "Added — add another"). */
  readonly justAdded: boolean;
  /** Nothing can be added now: a save is running, or the page behind has unsaved edits. */
  readonly locked: boolean;
  readonly saving: boolean;
  /** Resolves true once it is saved. */
  readonly onAdd: (recipe: Recipe, inputs: GalleryInputs) => Promise<boolean>;
}

export function RecipeCard({ api, recipe, settings, ctx, players, justAdded, locked, saving, onAdd }: RecipeCardProps) {
  const uid = useId();
  const [open, setOpen] = useState(false);
  const [choice, setChoice] = useState<Partial<GalleryInputs>>({});
  const [league, setLeague] = useState<SportsLeague>(SPORTS_LEAGUES[0].id);
  const [settled, setSettled] = useState(false);
  const item = useRef<HTMLLIElement>(null);

  // The control that was just used goes away (Add becomes "Added"): park focus on the status so Tab continues from here.
  useEffect(() => {
    if (!settled) return;
    item.current?.querySelector<HTMLElement>('[data-after-add]')?.focus();
    setSettled(false);
  }, [settled]);

  const sources = settings.sources.flatMap((s) => (s.id === null ? [] : [{ id: s.id, name: s.name }]));
  const base = initialInputs(settings, players.map((p) => p.key));
  const inputs: GalleryInputs = {
    ...base,
    ...choice,
    source: sources.some((s) => s.id === choice.source) ? choice.source ?? null : base.source ?? defaultSource(settings),
  };
  const set = (patch: Partial<GalleryInputs>) => setChoice({ ...choice, ...patch });

  const added = recipe.added(settings, inputs);
  const blocked = added ? null : blockedReason(settings, recipe, ctx);
  const built = recipe.build(settings, inputs);
  const problem = 'blocked' in built ? built.blocked : null;
  const hasInputs = recipe.inputs.length > 0;
  const panelId = `${uid}-inputs`;
  const disabled = locked || saving;

  const add = (
    <button class={`btn btn--primary btn--small${saving ? ' is-busy' : ''}`} type="button" disabled={disabled || problem !== null}
      aria-describedby={problem ? `${uid}-why` : undefined}
      onClick={() => {
        void onAdd(recipe, inputs).then((ok) => {
          if (!ok) return;
          setOpen(false);
          setSettled(true);
        });
      }}>
      {Icon.plus()}Add
    </button>
  );

  let action;
  if (blocked) {
    action = null;
  } else if (added && !recipe.repeatable) {
    action = <span class="recipe__done" role="status" tabIndex={-1} data-after-add>{Icon.check()}Added</span>;
  } else if (hasInputs) {
    action = (
      <button class="btn btn--small" type="button" aria-expanded={open} aria-controls={panelId} disabled={disabled} data-after-add
        onClick={() => setOpen(!open)}>
        {justAdded ? <>{Icon.check()}Added — add another</> : 'Set up'}
        <span class={`caret-turn${open ? ' is-open' : ''}`}>{Icon.caret()}</span>
      </button>
    );
  } else {
    action = add;
  }

  const teamPick = (l: SportsLeague, teamId: string | null, team?: { id: string; name: string }) => {
    setLeague(l);
    const pick: TeamPick | null = teamId !== null && team ? { league: l, id: team.id, name: team.name } : null;
    set({ team: pick });
  };

  return (
    <li class={`recipe${blocked ? ' is-blocked' : ''}`} data-recipe={recipe.id} ref={item}>
      <div class="recipe__row">
        <span class="tile">{Icon[RECIPE_ICON[recipe.id] ?? 'card']()}</span>
        <div class="recipe__text">
          <h3>{recipe.title}</h3>
          <p>{recipe.blurb}</p>
        </div>
        {action ? <div class="recipe__action">{action}</div> : null}
      </div>
      {blocked ? <p class="recipe__blocked" role="note">{Icon.alert()}<span>{blocked}</span></p> : null}
      {open && hasInputs && !blocked ? (
        <div class="recipe__panel" id={panelId}>
          <ul class="list recipe__inputs">
            {recipe.inputs.includes('team') ? (
              <LeagueTeamPicker api={api} idPrefix={`${uid}-team`} league={league} teamId={inputs.team?.id ?? null} onChange={teamPick} />
            ) : null}
            {recipe.inputs.includes('player') ? (
              <li>
                <label class="k" for={`${uid}-player`}>Player</label>
                <span>
                  <select class="select" id={`${uid}-player`} value={inputs.player ? playerValue(inputs.player) : ''}
                    onChange={(e) => set({ player: players.find((p) => playerValue(p.key) === e.currentTarget.value)?.key ?? null })}>
                    {(['Apple TV', 'Home Assistant'] as const).map((group) => {
                      const options = players.filter((p) => p.group === group);
                      return options.length === 0 ? null : (
                        <optgroup label={group} key={group}>
                          {options.map((p) => <option key={playerValue(p.key)} value={playerValue(p.key)}>{p.label}</option>)}
                        </optgroup>
                      );
                    })}
                  </select>
                </span>
              </li>
            ) : null}
            {recipe.inputs.includes('source') ? (
              <li>
                <label class="k" for={`${uid}-source`}>Play</label>
                <span>
                  <select class="select" id={`${uid}-source`} value={inputs.source ?? ''} onChange={(e) => set({ source: e.currentTarget.value })}>
                    {sources.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                  </select>
                </span>
              </li>
            ) : null}
            {recipe.inputs.includes('window') ? (
              <>
                <li>
                  <label class="k" for={`${uid}-start`}>From</label>
                  <span><input id={`${uid}-start`} type="time" value={inputs.start} onInput={(e) => set({ start: e.currentTarget.value })} /></span>
                </li>
                <li>
                  <label class="k" for={`${uid}-end`}>Until</label>
                  <span><input id={`${uid}-end`} type="time" value={inputs.end} onInput={(e) => set({ end: e.currentTarget.value })} /></span>
                </li>
              </>
            ) : null}
          </ul>
          <div class="recipe__foot">
            <span class="recipe__why" id={`${uid}-why`}>{problem ?? ''}</span>
            {add}
          </div>
        </div>
      ) : null}
    </li>
  );
}
