// One activity's template options and its "Active when" condition, as rows of a settings list.
// Each part takes its slice of the draft and reports a new one; errors are activity-relative paths ("template.title").
import type { Activity, ActivitySymbol, AlertSeverity, ActivityTemplate, Api, HaEntity, HaStateTrigger } from '../api';
import {
  ALERT_SEVERITIES, MAX_LEAD_MIN, MIN_LEAD_MIN, SPORTS_LEAGUES, TEXT_SYMBOLS, emptyCondition, isBuiltInRain, isBuiltInScore, parseSportsEntity, setRainSource,
  setScoreSource, sportsEntity, subtitleAttribute,
} from '../activitiesForm';
import type { FieldErrors } from '../formRules';
import { SensorFields } from '../pages/ruleFields';
import { LeagueTeamPicker } from './LeagueTeamPicker';
import { unitOf } from '../ruleFoot';

const SYMBOL_LABELS: Readonly<Record<ActivitySymbol, string>> = { bell: 'Bell', garage: 'Garage', cloud_rain: 'Rain cloud' };
const SEVERITY_LABELS: Readonly<Record<AlertSeverity, string>> = {
  Extreme: 'Extreme only', Severe: 'Severe and above', Moderate: 'Moderate and above', Minor: 'Minor and above', Unknown: 'Every alert',
};
const has = (errors: FieldErrors, key: string) => (key in errors ? 'true' : undefined);

type SubtitleKind = 'state' | 'since_change' | 'attribute';
const subtitleKind = (subtitle: string): SubtitleKind => (subtitleAttribute(subtitle) !== null ? 'attribute' : subtitle === 'since_change' ? 'since_change' : 'state');

export interface RainSourceProps {
  readonly id: string;
  readonly activity: Activity;
  readonly onChange: (activity: Activity) => void;
}

/** Where a rain activity gets its forecast: the built-in weather source, or a Home Assistant entity. */
export function RainSource({ id, activity, onChange }: RainSourceProps) {
  return (
    <li>
      <label class="k" for={`${id}-rain-source`}>Rain data from</label>
      <span>
        <select class="select" id={`${id}-rain-source`} value={isBuiltInRain(activity) ? 'builtin' : 'ha'}
          onChange={(e) => onChange(setRainSource(activity, e.currentTarget.value as 'builtin' | 'ha'))}>
          <option value="builtin">Built-in weather</option>
          <option value="ha">A Home Assistant entity</option>
        </select>
      </span>
    </li>
  );
}

export interface ScoreSourceProps {
  readonly id: string;
  readonly activity: Activity;
  readonly onChange: (activity: Activity) => void;
}

/** Where a score activity gets its game: the built-in ESPN source, or a Team Tracker entity in Home Assistant. */
export function ScoreSource({ id, activity, onChange }: ScoreSourceProps) {
  return (
    <li>
      <label class="k" for={`${id}-score-source`}>Score data from</label>
      <span>
        <select class="select" id={`${id}-score-source`} value={isBuiltInScore(activity) ? 'builtin' : 'ha'}
          onChange={(e) => onChange(setScoreSource(activity, e.currentTarget.value as 'builtin' | 'ha'))}>
          <option value="builtin">Built-in (ESPN)</option>
          <option value="ha">Home Assistant entity</option>
        </select>
      </span>
    </li>
  );
}

export interface SportsTeamFieldsProps {
  readonly api: Api;
  readonly id: string;
  readonly activity: Activity;
  readonly errors: FieldErrors;
  readonly onChange: (activity: Activity) => void;
}

/** The League and Team dropdowns of a built-in score activity (see LeagueTeamPicker). */
export function SportsTeamFields({ api, id, activity, errors, onChange }: SportsTeamFieldsProps) {
  const { league, teamId } = parseSportsEntity(activity.entity) ?? { league: SPORTS_LEAGUES[0].id, teamId: null };
  return (
    <LeagueTeamPicker api={api} idPrefix={id} league={league} teamId={teamId} invalid={'entity' in errors}
      onChange={(nextLeague, nextTeam) => onChange({ ...activity, entity: sportsEntity(nextLeague, nextTeam) })} />
  );
}

export interface TemplateFieldsProps {
  readonly id: string;
  readonly template: ActivityTemplate;
  /** Built-in rain always reads the `forecast` attribute, so it has nothing to name. */
  readonly builtIn?: boolean;
  readonly errors: FieldErrors;
  readonly onChange: (t: ActivityTemplate) => void;
}

export function TemplateFields({ id, template, builtIn = false, errors, onChange }: TemplateFieldsProps) {
  const field = (key: string, label: string, value: string, set: (v: string) => void, hint?: string) => (
    <li>
      <label class="k" for={`${id}-${key}`}>{label}</label>
      <span>
        <input class="text" id={`${id}-${key}`} type="text" autocomplete="off" spellcheck={false} value={value}
          placeholder={hint} aria-invalid={has(errors, `template.${key}`)} onInput={(e) => set(e.currentTarget.value)} />
      </span>
    </li>
  );
  if (template.type === 'rain') {
    if (builtIn) return null;
    return field('attribute', 'Forecast attribute', template.attribute, (attribute) => onChange({ ...template, attribute }));
  }
  if (template.type === 'alert') {
    return (
      <li>
        <label class="k" for={`${id}-min_severity`}>Show from</label>
        <span>
          <select class="select" id={`${id}-min_severity`} value={template.min_severity}
            onChange={(e) => onChange({ ...template, min_severity: e.currentTarget.value as AlertSeverity })}>
            {ALERT_SEVERITIES.map((s) => <option key={s} value={s}>{SEVERITY_LABELS[s]}</option>)}
          </select>
        </span>
      </li>
    );
  }
  if (template.type === 'calendar') {
    return (
      <li>
        <label class="k" for={`${id}-lead_min`}>Show it</label>
        <span>
          <input id={`${id}-lead_min`} type="number" inputMode="numeric" min={MIN_LEAD_MIN} max={MAX_LEAD_MIN}
            value={Number.isFinite(template.lead_min) ? template.lead_min : ''} aria-invalid={has(errors, 'template.lead_min')}
            onInput={(e) => {
              const raw = e.currentTarget.value;
              onChange({ ...template, lead_min: raw.trim() === '' ? Number.NaN : Number(raw) });
            }} /> min before it starts
        </span>
      </li>
    );
  }
  if (template.type === 'now_playing') return null; // the artwork, title and progress need no options
  if (template.type === 'score') {
    return field('note_attribute', 'Note attribute', template.note_attribute ?? '', (v) => onChange({ ...template, note_attribute: v }), 'optional, e.g. power_play');
  }
  const kind = subtitleKind(template.subtitle);
  return (
    <>
      {field('title', 'Title', template.title, (title) => onChange({ ...template, title }), 'Garage door open')}
      <li>
        <label class="k" for={`${id}-subtitle`}>Second line</label>
        <span>
          <select class="select" id={`${id}-subtitle`} value={kind}
            onChange={(e) => {
              const next = e.currentTarget.value as SubtitleKind;
              onChange({ ...template, subtitle: next === 'attribute' ? 'attribute:' : next });
            }}>
            <option value="state">The state</option>
            <option value="since_change">Time since it changed</option>
            <option value="attribute">An attribute</option>
          </select>
        </span>
      </li>
      {kind === 'attribute'
        ? field('subtitle', 'Attribute', subtitleAttribute(template.subtitle) ?? '', (v) => onChange({ ...template, subtitle: `attribute:${v}` }))
        : null}
      <li>
        <label class="k" for={`${id}-symbol`}>Symbol</label>
        <span>
          <select class="select" id={`${id}-symbol`} value={template.symbol}
            onChange={(e) => onChange({ ...template, symbol: e.currentTarget.value as ActivitySymbol })}>
            {TEXT_SYMBOLS.map((s) => <option key={s} value={s}>{SYMBOL_LABELS[s]}</option>)}
          </select>
        </span>
      </li>
    </>
  );
}

export interface ConditionFieldsProps {
  readonly api: Api;
  readonly id: string;
  readonly activity: Activity;
  readonly watched: HaEntity | null;
  readonly errors: FieldErrors;
  readonly onChange: (when: HaStateTrigger | null) => void;
  readonly onPick: (e: HaEntity) => void;
}

const DEFAULTS: Readonly<Record<Activity['template']['type'], string>> = {
  rain: 'Active while rain is forecast in the next hour.',
  text: 'Active whenever the entity has a value.',
  score: 'Active while the game is in progress. A built-in game also shows its final score for 30 minutes.',
  alert: 'Active while an alert at or above the minimum is in effect.',
  now_playing: 'Active while the player plays or is paused.',
  calendar: 'Active from the lead time before your next timed event until five minutes after it starts.',
};

/** The default condition, or a custom one on any entity (matched by state only: no hold, no time limit). */
export function ConditionFields({ api, id, activity, watched, errors, onChange, onPick }: ConditionFieldsProps) {
  const custom = activity.active_when !== null;
  // Condition errors come in as `active_when.*`; the sensor rows read them as `trigger.*`.
  const asTrigger = Object.fromEntries(Object.entries(errors).filter(([k]) => k.startsWith('active_when.')).map(([k, v]) => [k.replace('active_when.', 'trigger.'), v]));
  return (
    <>
      <li class="stack-sm">
        <span class="k" id={`${id}-when`}>Active when</span>
        <span class="ctrl">
          <span class="seg seg--sm" role="radiogroup" aria-labelledby={`${id}-when`}>
            <label><input type="radio" name={`${id}-when`} checked={!custom} onChange={() => onChange(null)} /><span>Default</span></label>
            <label><input type="radio" name={`${id}-when`} checked={custom} onChange={() => onChange(emptyCondition(activity.entity))} /><span>Custom</span></label>
          </span>
        </span>
        {custom ? null : <span class="hint">{DEFAULTS[activity.template.type]}</span>}
      </li>
      {activity.active_when ? (
        <SensorFields api={api} idPrefix={`${id}-`} held={false} trigger={activity.active_when} entity={watched}
          unit={watched ? unitOf(watched.state) : ''} errors={asTrigger} onChange={onChange} onPick={onPick} />
      ) : null}
    </>
  );
}
