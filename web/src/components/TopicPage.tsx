// One gallery topic's page: its sentence, only the pickers it needs with defaults filled in, and one Add. Styling and
// wiring, so a TDD exception; the logic is in gallery.ts and galleryTopics.ts.
import { useEffect, useId, useRef, useState } from 'preact/hooks';
import type { Api, PlayerKey, RulesSettings } from '../api';
import { SPORTS_LEAGUES, type SportsLeague } from '../activitiesForm';
import { defaultSource, initialInputs, type EntityPick, type GalleryContext, type GalleryInputs, type TeamPick } from '../gallery';
import { buildTopic, planTopic, topicBlocked, type Topic } from '../galleryTopics';
import { EntityPicker } from './EntityPicker';
import { LeagueTeamPicker } from './LeagueTeamPicker';
import { Icon } from './ui';

export interface PlayerOption {
  readonly key: PlayerKey;
  readonly label: string;
  readonly group: 'Apple TV' | 'Home Assistant';
}

/** A select's value for a player: which backend, then its id. */
export const playerValue = (k: PlayerKey): string => (k.device_id !== undefined ? `atv:${k.device_id}` : `ha:${k.entity_id}`);

export interface TopicPageProps {
  readonly api: Api;
  readonly topic: Topic;
  readonly settings: RulesSettings;
  readonly ctx: GalleryContext;
  readonly players: readonly PlayerOption[];
  /** The page behind has unsaved edits, or a save is running: nothing can be added now. */
  readonly locked: boolean;
  readonly saving: boolean;
  /** Resolves true once it is saved. */
  readonly onAdd: (topic: Topic, partIds: readonly string[], inputs: GalleryInputs) => Promise<boolean>;
}

export function TopicPage({ api, topic, settings, ctx, players, locked, saving, onAdd }: TopicPageProps) {
  const uid = useId();
  const page = useRef<HTMLDivElement>(null);
  const [choice, setChoice] = useState<Partial<GalleryInputs>>({});
  const [camera, setCamera] = useState(false);
  const [league, setLeague] = useState<SportsLeague>(SPORTS_LEAGUES[0].id);

  // Arrive on the first thing to fill in (or the page itself when there is nothing to do), so the keyboard follows the slide.
  useEffect(() => {
    const first = page.current?.querySelector<HTMLElement>('select, input, button:not([disabled])');
    (first ?? page.current)?.focus();
  }, []);

  const sources = settings.sources.flatMap((s) => (s.id === null ? [] : [{ id: s.id, name: s.name }]));
  const base = initialInputs(settings, players.map((p) => p.key));
  const inputs: GalleryInputs = {
    ...base,
    ...choice,
    source: sources.some((s) => s.id === choice.source) ? choice.source ?? null : defaultSource(settings),
  };
  const set = (patch: Partial<GalleryInputs>) => setChoice({ ...choice, ...patch });
  const pickEntity = (key: string, pick: EntityPick) => set({ entities: { ...inputs.entities, [key]: pick } });

  const plan = planTopic(settings, topic, inputs, camera, ctx);
  const reason = plan.added ? null : topicBlocked(settings, plan, ctx);
  const built = buildTopic(settings, topic, inputs, camera, ctx);
  const problem = reason ?? ('blocked' in built ? built.blocked : null);
  // "Pick a team." is what the empty picker already says; only a real obstacle gets a note.
  const note = problem !== null && (reason !== null || !problem.startsWith('Pick ')) ? problem : null;
  const ruleOnly = plan.toggle?.locked === true;
  const lede = ruleOnly ? `${topic.title} is already on the header. Add a rule to play the camera when it’s needed.` : topic.blurb;

  const teamPick = (l: SportsLeague, teamId: string | null, team?: { id: string; name: string }) => {
    setLeague(l);
    const pick: TeamPick | null = teamId !== null && team ? { league: l, id: team.id, name: team.name } : null;
    set({ team: pick });
  };

  if (plan.added) {
    return (
      <div class="topic" ref={page} tabIndex={-1}>
        <p class="sheet__lede" role="status">
          <span class="topic__done">{Icon.check()}</span>
          {topic.title} is already added. You can change it on the {topic.id === 'golden-hour' || topic.id === 'mornings' || topic.id === 'now-playing' ? 'Rules' : 'Activities'} page.
        </p>
      </div>
    );
  }

  const sourceRow = (
    <li>
      <label class="k" for={`${uid}-source`}>Play</label>
      <span>
        <select class="select" id={`${uid}-source`} value={inputs.source ?? ''} onChange={(e) => set({ source: e.currentTarget.value })}>
          {sources.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </select>
      </span>
    </li>
  );
  const asksTeam = plan.inputs.includes('team');
  const asksPlayer = plan.inputs.includes('player');
  const asksWindow = plan.inputs.includes('window');
  // The camera is the topic's own subject on a rule-only topic; it sits with the switch when the switch offers it.
  const sourceInMain = plan.inputs.includes('source') && plan.toggle === null;
  const sourceInSwitch = plan.inputs.includes('source') && plan.toggle !== null;
  const asksEntity = plan.entityInputs.length > 0;
  const mainRows = asksTeam || asksPlayer || asksWindow || sourceInMain || asksEntity;

  return (
    <div class="topic" ref={page} tabIndex={-1}>
      <p class="sheet__lede">{lede}</p>
      {mainRows ? (
        <ul class="list surface">
          {asksTeam ? <LeagueTeamPicker api={api} idPrefix={`${uid}-team`} league={league} teamId={inputs.team?.id ?? null} onChange={teamPick} /> : null}
          {asksPlayer ? (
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
          {plan.entityInputs.map((input) => {
            const pick = inputs.entities[input.key] ?? null;
            const labelId = `${uid}-${input.key}-label`;
            return (
              <li class="stack" key={input.key}>
                <span class="k" id={labelId}>{input.label}</span>
                <EntityPicker api={api} entity={pick && { ...pick, state: '' }} entityId={pick?.entity_id ?? ''} invalid={false} labelledBy={labelId}
                  domain={input.domains} placeholder={`Pick ${input.noun}`} showState={false}
                  onPick={(e) => pickEntity(input.key, { entity_id: e.entity_id, name: e.name })} />
              </li>
            );
          })}
          {sourceInMain ? sourceRow : null}
          {asksWindow ? (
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
      ) : null}
      {plan.toggle || sourceInSwitch ? (
        <ul class="list surface">
          {plan.toggle && !plan.toggle.locked ? (
            <li>
              <label class="k" for={`${uid}-camera`}>{plan.toggle.label}</label>
              <span class="switch">
                <input id={`${uid}-camera`} type="checkbox" role="switch" checked={camera} onChange={(e) => setCamera(e.currentTarget.checked)} />
                <span />
              </span>
            </li>
          ) : null}
          {plan.toggle?.on ? sourceRow : null}
        </ul>
      ) : null}
      {note ? <p class="topic__why" role="note">{Icon.alert()}<span>{note}</span></p> : null}
      <button class={`btn btn--primary btn--block${saving ? ' is-busy' : ''}`} type="button" disabled={locked || saving || problem !== null}
        onClick={() => void onAdd(topic, plan.parts.map((r) => r.id), inputs)}>
        {Icon.plus()}Add
      </button>
    </div>
  );
}
