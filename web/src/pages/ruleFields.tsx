// The rule editor's trigger rows and active hours. Each part takes its
// slice of the draft and reports a new one; errors are rule-relative paths ("trigger.days").
import { useState } from 'preact/hooks';
import type {
  ActiveHours, Api, Day, Expiry, HaEntity, HaEventTrigger, HaStateTrigger, NowPlayingTrigger, ScheduleTrigger, SportsTrigger, SunDay, SunEvent, SunTrigger,
  WeatherCondition, WeatherSeverity, WeatherTrigger,
} from '../api';
import { SPORTS_LEAGUES, parseSportsEntity, sportsEntity } from '../activitiesForm';
import { EntityPicker } from '../components/EntityPicker';
import { EventTypeChips } from '../components/EventTypeChips';
import { LeagueTeamPicker } from '../components/LeagueTeamPicker';
import { Track } from '../components/Track';
import { ValueList } from '../components/ValueList';
import type { FieldErrors } from '../formRules';
import {
  DEFAULT_EXPIRY_MIN, DEFAULT_WITHIN_MIN, HA_EVENT_DOMAINS, MAX_CAP_MIN, MAX_EXPIRY_MIN, MAX_HOLD_MIN, MAX_OFFSET_MIN, MAX_SHOW_FOR_S, MAX_WITHIN_MIN, MIN_SHOW_FOR_S,
  MIN_WITHIN_MIN, matchKind, setAnyOf, setHaEventEntity, setMatch, setWeatherCondition, switchMatch, toggleEventType, type MatchKind,
} from '../ruleForm';
import { crossesMidnight, isInstant, sunWindow } from '../ruleText';
import { NIGHT, nightWindows, onRail, sunTrack } from '../track';
import { isAgenda } from '../needsHa';

const DEFAULT_CAP_MIN = 30;
const DAYS: ReadonlyArray<readonly [Day, string, string]> = [
  ['mon', 'M', 'Monday'], ['tue', 'T', 'Tuesday'], ['wed', 'W', 'Wednesday'], ['thu', 'T', 'Thursday'],
  ['fri', 'F', 'Friday'], ['sat', 'S', 'Saturday'], ['sun', 'S', 'Sunday'],
];
const PRESETS: ReadonlyArray<readonly [string, readonly Day[]]> = [
  ['Every day', ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']],
  ['Weekdays', ['mon', 'tue', 'wed', 'thu', 'fri']],
  ['Weekends', ['sat', 'sun']],
];
const EVENTS: ReadonlyArray<readonly [SunEvent, string]> = [
  ['sunrise', 'Sunrise'], ['sunset', 'Sunset'], ['golden_hour_morning', 'Morning golden hour'], ['golden_hour_evening', 'Evening golden hour'],
];

/** A number field's value; blank stays NaN so validation can name it. */
const num = (v: string): number => (v.trim() === '' ? Number.NaN : Number(v));
const shown = (n: number): string => (Number.isFinite(n) ? String(n) : '');

const MATCH_KINDS: ReadonlyArray<readonly [MatchKind, string]> = [
  ['equals', 'Equals'], ['any_of', 'One of'], ['above', 'Above'], ['below', 'Below'],
];
const has = (errors: FieldErrors, ...keys: string[]) => keys.some((k) => k in errors);

function TimeRow({ id, label, value, nextDay = false, invalid, onChange }: {
  readonly id: string; readonly label: string; readonly value: string; readonly nextDay?: boolean;
  readonly invalid: boolean; readonly onChange: (v: string) => void;
}) {
  return (
    <li>
      <label class="k" for={id}>{label}</label>
      <span class="ctrl">
        {nextDay ? <span class="tag">Next day</span> : null}
        <input id={id} type="time" value={value} aria-invalid={invalid || undefined} onInput={(e) => onChange(e.currentTarget.value)} />
      </span>
    </li>
  );
}

// ---- Sun -----------------------------------------------------------------------------------

type Dir = 'before' | 'after';

function OffsetRow({ id, label, value, dir, refs, invalid, onChange }: {
  readonly id: string; readonly label: string; readonly value: number; readonly dir: Dir;
  readonly refs: readonly [string, string]; readonly invalid: boolean; readonly onChange: (minutes: number, dir: Dir) => void;
}) {
  const minutes = Number.isFinite(value) ? Math.abs(value) : Number.NaN;
  return (
    <li>
      <label class="k" for={id}>{label}</label>
      <span class="ctrl">
        <span>
          <input id={id} type="number" inputmode="numeric" min="0" max={MAX_OFFSET_MIN} value={shown(minutes)} aria-label={`${label} offset`}
            aria-invalid={invalid || undefined} onInput={(e) => onChange(num(e.currentTarget.value), dir)} />
          <span class="unit">min</span>
        </span>
        <select class="select" aria-label={`${label} before or after`} value={dir} onChange={(e) => onChange(minutes, e.currentTarget.value as Dir)}>
          <option value="before">{refs[0]}</option>
          <option value="after">{refs[1]}</option>
        </select>
      </span>
    </li>
  );
}

export interface SunFieldsProps {
  readonly trigger: SunTrigger;
  readonly today: SunDay;
  readonly tz: string;
  readonly now: Date;
  readonly errors: FieldErrors;
  readonly onChange: (t: SunTrigger) => void;
}

export function SunFields({ trigger, today, tz, now, errors, onChange }: SunFieldsProps) {
  // The sign lives in the select; a zero or blank offset keeps the direction last chosen.
  const [dirs, setDirs] = useState<{ start: Dir; end: Dir }>({
    start: trigger.start_offset_min < 0 ? 'before' : 'after',
    end: trigger.end_offset_min < 0 ? 'before' : 'after',
  });
  const instant = isInstant(trigger.event);
  const name = trigger.event === 'sunrise' ? 'sunrise' : 'sunset';
  const refs = (edge: 'starts' | 'ends'): [string, string] =>
    instant ? [`before ${name}`, `after ${name}`] : [`before it ${edge}`, `after it ${edge}`];
  const set = (key: 'start' | 'end') => (minutes: number, dir: Dir) => {
    setDirs({ ...dirs, [key]: dir });
    onChange({ ...trigger, [`${key}_offset_min`]: (dir === 'before' ? -1 : 1) * minutes });
  };
  const w = sunWindow(trigger, today);
  const rail = w ? sunTrack(w.start, w.end, tz) : null;
  const event = trigger.event === 'sunrise' ? today.sunrise : trigger.event === 'sunset' ? today.sunset : null;
  const pairInvalid = has(errors, 'trigger');
  return (
    <>
      <li>
        <label class="k" for="event">Sun event</label>
        <select class="select" id="event" value={trigger.event} onChange={(e) => onChange({ ...trigger, event: e.currentTarget.value as SunEvent })}>
          {EVENTS.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
        </select>
      </li>
      <OffsetRow id="start" label="Start" value={trigger.start_offset_min} dir={dirs.start} refs={refs('starts')}
        invalid={pairInvalid || has(errors, 'trigger.start_offset_min')} onChange={set('start')} />
      <OffsetRow id="end" label="End" value={trigger.end_offset_min} dir={dirs.end} refs={refs('ends')}
        invalid={pairInvalid || has(errors, 'trigger.end_offset_min')} onChange={set('end')} />
      {w && rail ? (
        <Track rail={rail} windows={[[onRail(w.start, tz, rail), onRail(w.end, tz, rail)]]}
          marker={event ? onRail(event, tz, rail) : null} now={onRail(now.toISOString(), tz, rail)} />
      ) : null}
    </>
  );
}

// ---- Schedule ------------------------------------------------------------------------------

export interface ScheduleFieldsProps {
  readonly trigger: ScheduleTrigger;
  readonly errors: FieldErrors;
  readonly onChange: (t: ScheduleTrigger) => void;
}

export function ScheduleFields({ trigger, errors, onChange }: ScheduleFieldsProps) {
  const on = new Set(trigger.days);
  const toggle = (d: Day) => onChange({ ...trigger, days: DAYS.map(([k]) => k).filter((k) => (k === d ? !on.has(k) : on.has(k))) });
  const pair = has(errors, 'trigger');
  const ok = !has(errors, 'trigger', 'trigger.start', 'trigger.end') && trigger.start !== trigger.end;
  return (
    <>
      <li class="stack">
        <span class="k" id="days-label">Days</span>
        <div class="days-line">
          <div class={`days${has(errors, 'trigger.days') ? ' is-invalid' : ''}`} role="group" aria-labelledby="days-label">
            {DAYS.map(([k, letter, full]) => (
              <button key={k} class="day" type="button" aria-pressed={on.has(k)} aria-label={full} onClick={() => toggle(k)}>{letter}</button>
            ))}
          </div>
          <div class="day-presets">
            {PRESETS.map(([label, days]) => (
              <button key={label} class="btn btn--small" type="button" onClick={() => onChange({ ...trigger, days })}>{label}</button>
            ))}
          </div>
        </div>
      </li>
      <TimeRow id="t-start" label="Start" value={trigger.start} invalid={pair || has(errors, 'trigger.start')}
        onChange={(start) => onChange({ ...trigger, start })} />
      <TimeRow id="t-end" label="End" value={trigger.end} nextDay={ok && crossesMidnight(trigger.start, trigger.end)}
        invalid={pair || has(errors, 'trigger.end')} onChange={(end) => onChange({ ...trigger, end })} />
      {ok ? <Track rail={NIGHT} windows={nightWindows(trigger.start, trigger.end)} neutral /> : null}
    </>
  );
}

// ---- Sensor --------------------------------------------------------------------------------

export interface SensorFieldsProps {
  readonly api: Api;
  readonly trigger: HaStateTrigger;
  readonly entity: HaEntity | null;
  readonly unit: string;
  readonly errors: FieldErrors;
  readonly onChange: (t: HaStateTrigger) => void;
  readonly onPick: (e: HaEntity) => void;
  /** Distinguishes the field ids when several conditions share a page. */
  readonly idPrefix?: string;
  /** Show the hold and cap rows. A condition that only gates something (an activity) has neither. */
  readonly held?: boolean;
}

export function SensorFields({ api, trigger, entity, unit, errors, onChange, onPick, idPrefix = '', held = true }: SensorFieldsProps) {
  const entId = `${idPrefix}ent-label`;
  const condId = `${idPrefix}cond-label`;
  const kind = matchKind(trigger.match);
  const m = trigger.match;
  const value = 'equals' in m ? m.equals : 'any_of' in m ? '' : shown('above' in m ? m.above : m.below);
  return (
    <>
      {isAgenda(trigger) ? (
        // The director's own count of today's events: nothing to search Home Assistant for.
        <li>
          <span class="k">Calendar agenda<small>Today’s events still to end, from your calendars</small></span>
          <button class="btn btn--small" type="button" onClick={() => onChange({ ...trigger, entity_id: '' })}>Use an entity instead</button>
        </li>
      ) : (
        <li class="stack">
          <span class="k" id={entId}>Home Assistant entity</span>
          <EntityPicker api={api} entity={entity} entityId={trigger.entity_id} invalid={has(errors, 'trigger.entity_id')} labelledBy={entId}
            onPick={(e) => {
              onPick(e);
              onChange({ ...trigger, entity_id: e.entity_id });
            }} />
        </li>
      )}
      <li class="stack-sm">
        <span class="k" id={condId}>Matches when it’s</span>
        <span class="ctrl">
          <span class="seg seg--sm" role="radiogroup" aria-labelledby={condId}>
            {MATCH_KINDS.map(([c, label]) => (
              <label key={c}>
                <input type="radio" name={`${idPrefix}cond`} checked={c === kind} onChange={() => onChange({ ...trigger, match: switchMatch(m, c) })} />
                <span>{label}</span>
              </label>
            ))}
          </span>
          {'any_of' in m ? null : <span>
            {kind === 'equals' ? (
              <input class="text" style={{ width: '96px' }} type="text" value={value} aria-label="Value" aria-invalid={has(errors, 'trigger.match') || undefined}
                onInput={(e) => onChange({ ...trigger, match: setMatch('equals', e.currentTarget.value) })} />
            ) : (
              <input type="number" inputmode="decimal" value={value} aria-label="Value" aria-invalid={has(errors, 'trigger.match') || undefined}
                onInput={(e) => onChange({ ...trigger, match: setMatch(kind as Exclude<MatchKind, 'any_of'>, e.currentTarget.value) })} />
            )}
            {kind !== 'equals' && unit ? <span class="unit">{unit}</span> : null}
          </span>}
        </span>
        {'any_of' in m ? (
          <ValueList labelledBy={condId} values={m.any_of} invalid={has(errors, 'trigger.match')}
            onChange={(values) => onChange({ ...trigger, match: setAnyOf(values) })} />
        ) : null}
      </li>
      {held ? (
        <>
          <HeldRows trigger={trigger} errors={errors} onChange={onChange}
            holdLabel="Keep playing after" holdHint="once it stops matching" capHint="even if it still matches" />
          <ExpiryRows api={api} trigger={trigger} errors={errors} onChange={onChange} idPrefix={idPrefix} />
        </>
      ) : null}
    </>
  );
}

const BLANK_EXPIRY: Expiry = { entity: '', attribute: null, after_min: DEFAULT_EXPIRY_MIN };

export interface ExpiryRowsProps {
  readonly api: Api;
  readonly trigger: HaStateTrigger;
  readonly errors: FieldErrors;
  readonly onChange: (t: HaStateTrigger) => void;
  readonly idPrefix?: string;
}

/** End the show some minutes after a time held in another entity (a delivery ETA), even if the sensor still matches. */
export function ExpiryRows({ api, trigger, errors, onChange, idPrefix = '' }: ExpiryRowsProps) {
  const expires = trigger.expires ?? null;
  // A switched-off expiry remembers its last value for when it comes back on.
  const [last, setLast] = useState<Expiry>(expires ?? BLANK_EXPIRY);
  const labelId = `${idPrefix}expires-ent-label`;
  const set = (next: Expiry) => onChange({ ...trigger, expires: next });
  return (
    <>
      <li>
        <label class="k" for={`${idPrefix}expires`}>End after a time passes<small>e.g. a delivery ETA</small></label>
        <span class="ctrl">
          <span class="switch">
            <input type="checkbox" role="switch" id={`${idPrefix}expires`} checked={expires !== null} onChange={() => {
              if (expires !== null) setLast(expires);
              onChange({ ...trigger, expires: expires !== null ? null : last });
            }} />
            <span />
          </span>
        </span>
      </li>
      {expires === null ? null : (
        <>
          <li class="stack">
            <span class="k" id={labelId}>Entity holding the time</span>
            <EntityPicker api={api} entity={null} entityId={expires.entity} invalid={has(errors, 'trigger.expires.entity')} labelledBy={labelId}
              placeholder="Pick the entity with the time" showState={false} onPick={(e) => set({ ...expires, entity: e.entity_id })} />
          </li>
          <li>
            <label class="k" for={`${idPrefix}expires-attr`}>Attribute<small>blank reads its state</small></label>
            <span class="ctrl">
              <input id={`${idPrefix}expires-attr`} class="text" style={{ width: '140px' }} type="text" value={expires.attribute ?? ''}
                aria-invalid={has(errors, 'trigger.expires.attribute') || undefined}
                onInput={(e) => set({ ...expires, attribute: e.currentTarget.value === '' ? null : e.currentTarget.value })} />
            </span>
          </li>
          <li>
            <label class="k" for={`${idPrefix}expires-min`}>End</label>
            <span class="ctrl">
              <span>
                <input id={`${idPrefix}expires-min`} type="number" inputmode="numeric" min="0" max={MAX_EXPIRY_MIN} value={shown(expires.after_min)}
                  aria-invalid={has(errors, 'trigger.expires.after_min') || undefined} onInput={(e) => set({ ...expires, after_min: num(e.currentTarget.value) })} />
                <span class="unit">min after</span>
              </span>
            </span>
          </li>
        </>
      )}
    </>
  );
}

export interface HaEventFieldsProps {
  readonly api: Api;
  readonly trigger: HaEventTrigger;
  readonly entity: HaEntity | null;
  readonly errors: FieldErrors;
  readonly onPick: (e: HaEntity) => void;
  readonly onChange: (t: HaEventTrigger) => void;
}

/** A pop-up's entity, the event types it listens for (event entities only) and how long it stays up. */
export function HaEventFields({ api, trigger, entity, errors, onPick, onChange }: HaEventFieldsProps) {
  const isEvent = trigger.entity_id.startsWith('event.');
  return (
    <>
      <li class="stack">
        <span class="k" id="ev-ent-label">Event or binary sensor</span>
        <EntityPicker api={api} entity={entity} entityId={trigger.entity_id} invalid={has(errors, 'trigger.entity_id')} labelledBy="ev-ent-label"
          domain={HA_EVENT_DOMAINS} placeholder="Pick a doorbell or detection"
          onPick={(e) => {
            onPick(e);
            onChange(setHaEventEntity(trigger, e.entity_id));
          }} />
      </li>
      {isEvent ? (
        <li class="stack">
          <span class="k" id="ev-types-label">Event types</span>
          <EventTypeChips labelledBy="ev-types-label" chosen={trigger.event_types} known={entity?.event_types}
            invalid={has(errors, 'trigger.event_types')} onToggle={(type) => onChange(toggleEventType(trigger, type))} />
        </li>
      ) : null}
      <li>
        <label class="k" for="show-for">Show for</label>
        <span class="ctrl">
          <span>
            <input id="show-for" type="number" inputmode="numeric" min={MIN_SHOW_FOR_S} max={MAX_SHOW_FOR_S} value={shown(trigger.show_for_s)}
              aria-invalid={has(errors, 'trigger.show_for_s') || undefined} onInput={(e) => onChange({ ...trigger, show_for_s: num(e.currentTarget.value) })} />
            <span class="unit">s</span>
          </span>
        </span>
      </li>
    </>
  );
}

export interface HeldRowsProps<T extends HaStateTrigger | NowPlayingTrigger | WeatherTrigger> {
  readonly trigger: T;
  readonly errors: FieldErrors;
  readonly onChange: (t: T) => void;
  readonly holdLabel: string;
  readonly holdHint: string;
  readonly capHint: string;
}

/** Hold and cap: shared by the triggers that keep playing after they stop matching. */
export function HeldRows<T extends HaStateTrigger | NowPlayingTrigger | WeatherTrigger>({ trigger, errors, onChange, holdLabel, holdHint, capHint }: HeldRowsProps<T>) {
  // A switched-off cap remembers its last value for when it comes back on.
  const [lastCap, setLastCap] = useState(trigger.max_min ?? DEFAULT_CAP_MIN);
  const capOn = trigger.max_min !== null;
  return (
    <>
      <li>
        <label class="k" for="hold">{holdLabel}<small>{holdHint}</small></label>
        <span class="ctrl">
          <span>
            <input id="hold" type="number" inputmode="numeric" min="0" max={MAX_HOLD_MIN} value={shown(trigger.hold_after_min)}
              aria-invalid={has(errors, 'trigger.hold_after_min') || undefined} onInput={(e) => onChange({ ...trigger, hold_after_min: num(e.currentTarget.value) })} />
            <span class="unit">min</span>
          </span>
        </span>
      </li>
      <li>
        <label class="k" for="cap">Limit each show<small>{capHint}</small></label>
        <span class="ctrl">
          <span style={capOn ? undefined : { opacity: 0.4 }}>
            <input type="number" inputmode="numeric" min="1" max={MAX_CAP_MIN} aria-label="Limit in minutes" disabled={!capOn}
              value={shown(capOn ? trigger.max_min ?? Number.NaN : lastCap)} aria-invalid={has(errors, 'trigger.max_min') || undefined}
              onInput={(e) => onChange({ ...trigger, max_min: num(e.currentTarget.value) })} />
            <span class="unit">min</span>
          </span>
          <span class="switch">
            <input type="checkbox" role="switch" id="cap" checked={capOn} onChange={() => {
              if (capOn) setLastCap(trigger.max_min ?? DEFAULT_CAP_MIN);
              onChange({ ...trigger, max_min: capOn ? null : lastCap });
            }} />
            <span />
          </span>
        </span>
      </li>
    </>
  );
}

// ---- Weather -------------------------------------------------------------------------------

const CONDITIONS: ReadonlyArray<readonly [WeatherCondition, string]> = [
  ['alert', 'Weather alert active'], ['raining', 'Raining now'], ['rain_within', 'Rain expected within…'],
];
const SEVERITIES: ReadonlyArray<readonly [WeatherSeverity, string]> = [
  ['moderate', 'Moderate or worse'], ['severe', 'Severe or worse'], ['extreme', 'Extreme only'],
];

export interface WeatherFieldsProps {
  readonly trigger: WeatherTrigger;
  readonly errors: FieldErrors;
  readonly onChange: (t: WeatherTrigger) => void;
}

export function WeatherFields({ trigger, errors, onChange }: WeatherFieldsProps) {
  return (
    <>
      <li>
        <label class="k" for="weather-condition">Starts when</label>
        <select class="select" id="weather-condition" value={trigger.condition}
          onChange={(e) => onChange(setWeatherCondition(trigger, e.currentTarget.value as WeatherCondition))}>
          {CONDITIONS.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
        </select>
      </li>
      {trigger.condition === 'alert' ? (
        <li>
          <label class="k" for="weather-severity">Severity</label>
          <select class="select" id="weather-severity" value={trigger.min_severity}
            onChange={(e) => onChange({ ...trigger, min_severity: e.currentTarget.value as WeatherSeverity })}>
            {SEVERITIES.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
          </select>
        </li>
      ) : null}
      {trigger.condition === 'rain_within' ? (
        <li>
          <label class="k" for="weather-within">Within</label>
          <span class="ctrl">
            <span>
              <input id="weather-within" type="number" inputmode="numeric" min={MIN_WITHIN_MIN} max={MAX_WITHIN_MIN}
                value={shown(trigger.within_min ?? DEFAULT_WITHIN_MIN)} aria-invalid={has(errors, 'trigger.within_min') || undefined}
                onInput={(e) => onChange({ ...trigger, within_min: num(e.currentTarget.value) })} />
              <span class="unit">min</span>
            </span>
          </span>
        </li>
      ) : null}
      <HeldRows trigger={trigger} errors={errors} onChange={onChange}
        holdLabel="Keep playing after" holdHint={trigger.condition === 'alert' ? 'once the alert clears' : 'once the rain stops'}
        capHint="even if it still matches" />
    </>
  );
}

export interface SportsFieldsProps {
  readonly api: Api;
  readonly trigger: SportsTrigger;
  readonly errors: FieldErrors;
  readonly onChange: (t: SportsTrigger) => void;
  /** The chosen team's name once its league's list is loaded; undefined when none is chosen. */
  readonly onTeamName?: (name: string | undefined) => void;
}

/** League and Team, like a score activity's. The trigger holds only the id, so the name is reported separately. */
export function SportsFields({ api, trigger, errors, onChange, onTeamName }: SportsFieldsProps) {
  const { league, teamId } = parseSportsEntity(trigger.team) ?? { league: SPORTS_LEAGUES[0].id, teamId: null };
  return (
    <LeagueTeamPicker api={api} idPrefix="sports" league={league} teamId={teamId} invalid={has(errors, 'trigger.team')}
      onChange={(nextLeague, nextTeam) => onChange({ ...trigger, team: sportsEntity(nextLeague, nextTeam) })}
      onTeamResolved={(team) => onTeamName?.(team?.name)} />
  );
}

// ---- Active hours --------------------------------------------------------------------------

export const DEFAULT_HOURS: ActiveHours = { start: '19:00', end: '07:00' };

export interface HoursFieldsProps {
  readonly hours: ActiveHours | null;
  readonly errors: FieldErrors;
  readonly onChange: (h: ActiveHours | null) => void;
}

export function HoursFields({ hours, errors, onChange }: HoursFieldsProps) {
  const [last, setLast] = useState<ActiveHours>(hours ?? DEFAULT_HOURS);
  const pair = has(errors, 'active_hours');
  const ok = hours !== null && !has(errors, 'active_hours', 'active_hours.start', 'active_hours.end') && hours.start !== hours.end;
  return (
    <ul class="list surface">
      <li>
        <label class="k" for="hours-on">Only between</label>
        <span class="switch">
          <input type="checkbox" role="switch" id="hours-on" checked={hours !== null} onChange={() => {
            if (hours) setLast(hours);
            onChange(hours ? null : last);
          }} />
          <span />
        </span>
      </li>
      {hours ? (
        <>
          <TimeRow id="h-from" label="From" value={hours.start} invalid={pair || has(errors, 'active_hours.start')}
            onChange={(start) => onChange({ ...hours, start })} />
          <TimeRow id="h-to" label="To" value={hours.end} nextDay={ok && crossesMidnight(hours.start, hours.end)}
            invalid={pair || has(errors, 'active_hours.end')} onChange={(end) => onChange({ ...hours, end })} />
          {ok ? <Track rail={NIGHT} windows={nightWindows(hours.start, hours.end)} neutral /> : null}
        </>
      ) : null}
    </ul>
  );
}
