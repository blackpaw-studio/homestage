// One rule: Rule / When / Active hours, the save bar, an inline delete, and the readback aside.
import { Fragment } from 'preact';
import { useEffect, useState } from 'preact/hooks';
import type { AppleTv, AtvApp, HaEntity, HaPlayer, Rule, RulesSettings, Trigger, TriggerType } from '../api';
import { matchesNow, playingSummary } from '../atvModel';
import { countChanges } from '../changes';
import { useHaPlayer } from '../components/HaPlayerFields';
import { NowPlayingFields, useAppList } from '../components/NowPlayingFields';
import { matchesNowHa, playerSummary } from '../haPlayerModel';
import { BackLink, Thumb } from '../components/v3';
import { Button, Icon, Notice } from '../components/ui';
import { fmtAtDay, fmtRange, fmtTime } from '../format';
import { NEW_ID } from '../navigation';
import { haEventFoot, nowPlayingFoot, scheduleFoot, sensorFoot, sportsFoot, sunFoot, unitOf, weatherFoot, weatherSourceNote } from '../ruleFoot';
import { emptyRule, isRotate, ruleErrorsFromServer, setRotate, switchTrigger, toRulePayload, validateRule } from '../ruleForm';
import { ruleStatusLine } from '../ruleStatus';
import { AGENDA_TODAY } from '../activitiesForm';
import { clock12, readback, sunWindow, type AppNames, type TextPart } from '../ruleText';
import { upsertItem, asNew } from '../upsert';
import { ConflictNotice, DeletedNotice, ErrorSummary, GroupFoot, SaveBar, useEditorSave, type EditorProps } from './common';
import { HaEventFields, HoursFields, ScheduleFields, SensorFields, SportsFields, SunFields, WeatherFields } from './ruleFields';

export interface RuleEditorProps extends EditorProps {
  readonly id: string;
  readonly entities: Readonly<Record<string, HaEntity>>;
  /** Null while GET /api/apple-tvs loads. */
  readonly appleTvs: readonly AppleTv[] | null;
}

const TYPES: ReadonlyArray<readonly [TriggerType, 'sun' | 'calendar' | 'sensor' | 'nowPlaying' | 'cloudRain' | 'ball' | 'doorbell', string]> = [
  ['sun', 'sun', 'Sun'], ['schedule', 'calendar', 'Schedule'], ['ha_state', 'sensor', 'Sensor'], ['now_playing', 'nowPlaying', 'Now Playing'],
  ['weather', 'cloudRain', 'Weather'], ['sports', 'ball', 'Team game'], ['ha_event', 'doorbell', 'HA event'],
];

/** The visible tile label is short; screen readers and tests get the full name. */
const FULL_LABEL: Partial<Record<TriggerType, string>> = { sports: 'Team game is live' };

/** Names for a trigger's apps: what it has played, then its installed list. */
const appNames = (atv: AppleTv | null, installed: readonly AtvApp[] | null): AppNames =>
  Object.fromEntries([...(installed ?? []), ...(atv?.recent_apps ?? [])].map((a) => [a.bundle_id, a.name]));
const HA_TEXT = { connected: 'Connected', disconnected: 'Disconnected', unconfigured: 'Not configured' } as const;

const Parts = ({ parts }: { readonly parts: readonly TextPart[] }) => (
  <>{parts.map((p, i) => (p.bold ? <b key={i}>{p.text}</b> : <span key={i}>{p.text}</span>))}</>
);

/** Errors for one group: the keys under `prefix`, joined into the group footer's sentence. */
const groupError = (errors: Readonly<Record<string, string>>, prefix: string): string | null => {
  const msgs = Object.entries(errors).filter(([k]) => k === prefix || k.startsWith(`${prefix}.`)).map(([, v]) => v);
  return msgs.length ? [...new Set(msgs)].join(' ') : null;
};

export function RuleEditor({ api, status, frames, now, loaded, onSaved, onDirtyChange, go, id, entities, appleTvs }: RuleEditorProps) {
  const isNew = id === NEW_ID;
  const sources = loaded.settings.sources;
  const found = loaded.settings.rules.find((r) => r.id === id);
  const [original, setOriginal] = useState<Rule | null>(() => (isNew ? emptyRule(sources[0]?.id ?? '') : found ?? null));
  const [draft, setDraft] = useState<Rule | null>(original);
  const [stash, setStash] = useState<Partial<Record<TriggerType, Trigger>>>({});
  const [picked, setPicked] = useState<HaEntity | null>(null);
  const [teamName, setTeamName] = useState<string | undefined>(undefined);
  const [tried, setTried] = useState(false);
  const [savedAt, setSavedAt] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const save = useEditorSave(api, loaded, onSaved);
  const tz = loaded.info.location.tz;
  const changes = draft && original ? countChanges(original, draft) : 0;
  const npTrigger = draft?.trigger.type === 'now_playing' ? draft.trigger : null;
  const atv = (npTrigger && appleTvs?.find((d) => d.id === npTrigger.device_id)) || null;
  const appList = useAppList(api, npTrigger?.device_id ?? '', atv?.paired.companion ?? false, atv?.status === 'connected');
  const haPlayer = useHaPlayer(api, npTrigger?.entity_id ?? '', savedAt ?? '');

  useEffect(() => onDirtyChange(changes > 0), [changes, onDirtyChange]);
  useEffect(() => () => onDirtyChange(false), [onDirtyChange]);

  if (!draft || !original) {
    return (
      <>
        <div class="page-head"><BackLink href="#/rules" label="Rules" /><h1>Rule not found</h1></div>
        <Notice tone="error" title="This rule doesn’t exist">It may have been deleted on another device. <a href="#/rules">Back to Rules</a></Notice>
      </>
    );
  }

  // Deleted on another tab or device (seen after a 409 reloads the latest settings).
  const deletedElsewhere = !isNew && !loaded.settings.rules.some((r) => r.id === id);
  const index = isNew ? loaded.settings.rules.length : loaded.settings.rules.findIndex((r) => r.id === id);
  const sourceIds = sources.flatMap((s) => (s.id ? [s.id] : []));
  const errors = { ...(tried ? validateRule(draft, sourceIds) : {}), ...ruleErrorsFromServer(save.fields, index) };
  const errorCount = Object.keys(errors).length;
  const trig = draft.trigger;
  const entity = trig.type === 'ha_state' || trig.type === 'ha_event' ? (picked?.entity_id === trig.entity_id ? picked : entities[trig.entity_id] ?? null) : null;
  const unit = entity ? unitOf(entity.state) : '';
  const apps = appNames(atv, appList.apps);
  const haEntity = trig.type === 'now_playing' && trig.entity_id !== undefined
    ? (picked?.entity_id === trig.entity_id ? picked : entities[trig.entity_id] ?? null) : null;
  const subject = trig.type === 'sports' ? teamName
    : trig.type !== 'now_playing' ? entity?.name
    : trig.entity_id !== undefined ? haPlayer?.name ?? haEntity?.name ?? 'the media player' : atv?.name ?? 'the Apple TV';
  const source = sources.find((s) => s.id === draft.source_id);
  const set = (patch: Partial<Rule>) => setDraft({ ...draft, ...patch });

  const switchType = (type: TriggerType) => {
    setStash({ ...stash, [trig.type]: trig });
    const next = stash[type] ?? switchTrigger(draft, type).trigger;
    // With one Apple TV there's nothing to pick.
    const only = next.type === 'now_playing' && next.device_id === '' && appleTvs?.length === 1 ? appleTvs[0] : null;
    set({ trigger: only && next.type === 'now_playing' ? { ...next, device_id: only.id, entity_id: undefined } : next });
  };

  const apply = (payload: Rule) => (base: RulesSettings): RulesSettings => {
    const out = upsertItem(base.rules, payload);
    if (out.kind === 'deleted') throw new Error('This rule was deleted elsewhere.');
    return { ...base, rules: out.items };
  };
  const submit = async (e?: Event, saveAsNew = false) => {
    e?.preventDefault();
    if (deletedElsewhere && !saveAsNew) return;
    setTried(true);
    if (Object.keys(validateRule(draft, sourceIds)).length) return;
    const payload = saveAsNew ? asNew(toRulePayload(draft)) : toRulePayload(draft);
    const res = await save.save(apply(payload));
    if (!res) return;
    if (isNew || saveAsNew) {
      go('#/rules');
      return;
    }
    const saved = res.settings.rules.find((r) => r.id === id) ?? payload;
    setOriginal(saved);
    setDraft(saved);
    setTried(false);
    setSavedAt(fmtTime(new Date().toISOString(), tz));
  };
  const discard = () => {
    setDraft(original);
    setTried(false);
    save.dismiss();
  };
  const discardMine = () => {
    const latest = save.conflict?.settings.rules.find((r) => r.id === id);
    save.dismiss();
    if (!latest && !isNew) {
      go('#/rules');
      return;
    }
    if (latest) {
      setOriginal(latest);
      setDraft(latest);
    } else discard();
  };
  const remove = async () => {
    const res = await save.save((base) => ({ ...base, rules: base.rules.filter((r) => r.id !== id) }));
    if (res) go('#/rules');
  };

  const title = isNew ? 'New rule' : original.name;
  const line = ruleStatusLine(original, status, now, tz);
  const sub = isNew ? 'Not saved yet' : `Rule ${index + 1} of ${loaded.settings.rules.length} · ${line.text[0]?.toLowerCase()}${line.text.slice(1)}`;

  return (
    <>
      <div class="page-head">
        <BackLink href="#/rules" label="Rules" />
        <h1>{title}</h1>
        <p>{sub}</p>
      </div>
      <div class="editor">
        <form class="editor__form" novalidate onSubmit={submit}>
          {deletedElsewhere ? (
            <DeletedNotice noun="rule" busy={save.saving} onSaveAsNew={() => void submit(undefined, true)} onDiscard={() => go('#/rules')} />
          ) : save.conflict ? <ConflictNotice busy={save.saving} onKeepMine={() => void submit()} onDiscardMine={discardMine} /> : null}
          {save.problem ? <Notice tone="error" title="Couldn’t save">{save.problem}</Notice> : null}
          <ErrorSummary count={errorCount} />

          <section class="group" aria-labelledby="g-rule">
            <h2 class="group__label" id="g-rule">Rule</h2>
            <ul class="list surface">
              <li class="name-row">
                <label class="k" for="name">Name</label>
                <input class="text" id="name" type="text" autocomplete="off" maxlength={40} value={draft.name}
                  aria-invalid={'name' in errors || undefined} onInput={(e) => set({ name: e.currentTarget.value })} />
              </li>
              <li>
                <label class="k" for="source">Plays</label>
                <select class="select" id="source" value={draft.source_id} aria-invalid={'source_id' in errors || undefined}
                  onChange={(e) => set({ source_id: e.currentTarget.value })}>
                  {sources.map((s) => <option key={s.id} value={s.id ?? ''}>{s.name}</option>)}
                </select>
              </li>
              <li>
                <label class="k" for="enabled">On</label>
                <span class="switch">
                  <input type="checkbox" role="switch" id="enabled" checked={draft.enabled} onChange={() => set({ enabled: !draft.enabled })} />
                  <span />
                </span>
              </li>
              <li>
                <label class="k" for="rotate">Rotate with others</label>
                <span class="switch">
                  <input type="checkbox" role="switch" id="rotate" aria-describedby="rotate-help" checked={isRotate(draft)}
                    onChange={() => setDraft(setRotate(draft, !isRotate(draft)))} />
                  <span />
                </span>
              </li>
            </ul>
            <GroupFoot error={groupError(errors, 'name') ?? groupError(errors, 'source_id')}>
              <span id="rotate-help">
                Take-over rules always win. Rotating rules share the screen, a few minutes each. A rotating rule’s hold and cap keep running while it waits its turn.
              </span>
            </GroupFoot>
          </section>

          <section class="group" aria-labelledby="g-trigger">
            <h2 class="group__label" id="g-trigger">When</h2>
            <ul class="list surface" style={trig.type === 'ha_state' || trig.type === 'ha_event' || trig.type === 'now_playing' || trig.type === 'weather' || trig.type === 'sports' ? { overflow: 'visible' } : undefined}>
              <li class="seg-row">
                <div class="seg seg--4" role="radiogroup" aria-label="Trigger">
                  {TYPES.map(([v, icon, label]) => (
                    <label key={v}>
                      <input type="radio" name="trigger" value={v} aria-label={FULL_LABEL[v]} checked={trig.type === v} onChange={() => switchType(v)} />
                      <span>{Icon[icon]()}{label}</span>
                    </label>
                  ))}
                </div>
              </li>
              {trig.type === 'sun' ? (
                <SunFields key="sun" trigger={trig} today={status.sun.today} tz={tz} now={now} errors={errors} onChange={(t) => set({ trigger: t })} />
              ) : trig.type === 'schedule' ? (
                <ScheduleFields trigger={trig} errors={errors} onChange={(t) => set({ trigger: t })} />
              ) : trig.type === 'ha_state' ? (
                <SensorFields api={api} trigger={trig} entity={entity} unit={unit} errors={errors} onPick={setPicked} onChange={(t) => set({ trigger: t })} />
              ) : trig.type === 'ha_event' ? (
                <HaEventFields api={api} trigger={trig} entity={entity} errors={errors} onPick={setPicked} onChange={(t) => set({ trigger: t })} />
              ) : trig.type === 'weather' ? (
                <WeatherFields trigger={trig} errors={errors} onChange={(t) => set({ trigger: t })} />
              ) : trig.type === 'sports' ? (
                <SportsFields api={api} trigger={trig} errors={errors} onChange={(t) => set({ trigger: t })} onTeamName={setTeamName} />
              ) : (
                <NowPlayingFields api={api} trigger={trig} haPlayer={haPlayer} haEntity={haEntity} onPickEntity={setPicked}
                  list={appList} devices={appleTvs} errors={errors} onChange={(t) => set({ trigger: t })} />
              )}
            </ul>
            {(() => {
              const error = groupError(errors, 'trigger');
              if (error) return <GroupFoot error={error} />;
              const parts = trig.type === 'sun' ? sunFoot(trig, status.sun.today, tz)
                : trig.type === 'schedule' ? scheduleFoot(trig)
                  : trig.type === 'ha_state' ? sensorFoot(trig, unit)
                    : trig.type === 'ha_event' ? haEventFoot(trig, subject ?? (trig.entity_id || 'the entity'))
                    : trig.type === 'weather' ? weatherFoot(trig)
                      : trig.type === 'sports' ? sportsFoot(trig, teamName) : nowPlayingFoot(trig, subject ?? 'the Apple TV', apps);
              return <GroupFoot><Parts parts={parts} /></GroupFoot>;
            })()}
            {needsHa(trig) && status.ha === 'unconfigured' ? (
              <div style={{ marginTop: 'var(--s-3)' }}>
                <Notice tone="info" title="Home Assistant isn’t configured">This rule can be saved but won’t match until it is.</Notice>
              </div>
            ) : null}
            {trig.type === 'weather' && weatherSourceNote(trig, status.weather) ? (
              <div style={{ marginTop: 'var(--s-3)' }}>
                <Notice tone="info" title={weatherSourceNote(trig, status.weather) ?? ''}>You can still save this rule.</Notice>
              </div>
            ) : null}
          </section>

          <section class="group" aria-labelledby="g-hours">
            <h2 class="group__label" id="g-hours">Active hours</h2>
            <HoursFields hours={draft.active_hours} errors={errors} onChange={(h) => set({ active_hours: h })} />
            <GroupFoot error={groupError(errors, 'active_hours')}>
              {draft.active_hours
                ? <>Outside <b>{clock12(draft.active_hours.start)} – {clock12(draft.active_hours.end)}</b> this rule never matches.</>
                : 'Off: the rule can match at any hour. Turn it on to limit it to part of the day.'}
            </GroupFoot>
          </section>

          <SaveBar changes={changes} saving={save.saving} label="Save rule" savedAt={savedAt} onDiscard={discard}
            waiting={deletedElsewhere ? 'deleted elsewhere' : null} />

          {isNew || deletedElsewhere ? null : (
            <section class="group" aria-labelledby="g-delete">
              <h2 class="visually-hidden" id="g-delete">Delete</h2>
              <ul class="list surface">
                <li class="danger-row">
                  <span class="k">Delete this rule</span>
                  <button class="btn btn--danger btn--small" type="button" aria-expanded={confirmDelete} onClick={() => setConfirmDelete(true)}>Delete rule</button>
                </li>
              </ul>
              {confirmDelete ? (
                <div class="row-note row-note--danger" role="alert" style={{ marginLeft: 0, marginTop: 'var(--s-3)' }}>
                  {Icon.alert()}
                  <div>
                    <strong>Delete {original.name}?</strong>
                    Its source stays in your library. This can’t be undone.
                    <div class="notice__actions">
                      <Button small label="Cancel" disabled={save.saving} onClick={() => setConfirmDelete(false)} />
                      <button class={`btn btn--danger btn--small${save.saving ? ' is-busy' : ''}`} type="button" disabled={save.saving} onClick={() => void remove()}>Delete rule</button>
                    </div>
                  </div>
                </div>
              ) : <p class="group__foot">The source stays in your library.</p>}
            </section>
          )}
        </form>

        <aside class="editor__aside" aria-label="What this rule does">
          <section class="card surface readback" aria-live="polite">
            {source ? <Thumb source={source} frames={frames} class="preview" label={`${source.name} at its saved crop`} /> : <div class="preview" />}
            <div style={{ display: 'grid', gap: 'var(--s-4)' }}>
              <p class="readback__text"><Parts parts={readback(draft, source?.name ?? 'no source', subject, unit, apps)} /></p>
              <dl>
                {facts(draft, original, changes, status, now, tz, entity, atv, haPlayer).map(([k, v, tone]) => (
                  <Fragment key={k}>
                    <dt>{k}</dt>
                    <dd class={tone ? `is-${tone}` : undefined}>{v}</dd>
                  </Fragment>
                ))}
              </dl>
            </div>
          </section>
        </aside>
      </div>
    </>
  );
}

/** Whether only Home Assistant can answer the trigger: the agenda is the director's own. */
const needsHa = (t: Trigger): boolean => t.type === 'ha_event' || (t.type === 'ha_state' && t.entity_id !== AGENDA_TODAY);

/** A fact, and its tone: wait (gray, it changes on its own) or live (gold, something plays). */
type Fact = readonly [string, string, ('wait' | 'live')?];

function facts(draft: Rule, original: Rule, changes: number, status: EditorProps['status'], now: Date, tz: string,
  entity: HaEntity | null, atv: AppleTv | null, haPlayer: HaPlayer | null): Fact[] {
  const t = draft.trigger;
  if (t.type === 'sun') {
    const day = (d: typeof status.sun.today) => {
      const w = sunWindow(t, d);
      return w ? fmtRange(w.start, w.end, tz) : 'No window';
    };
    return [['Today', day(status.sun.today)], ['Tomorrow', day(status.sun.tomorrow)]];
  }
  if (t.type === 'ha_event') return [['Entity now', entity?.state || '—', 'wait'], ['Home Assistant', HA_TEXT[status.ha]]];
  if (t.type === 'ha_state' && !needsHa(t)) return [['Reads', 'Your calendars']];
  if (t.type === 'ha_state') return [['Sensor now', entity?.state || '—', 'wait'], ['Home Assistant', HA_TEXT[status.ha]]];
  if (t.type === 'weather') {
    const source = t.condition === 'alert' ? status.weather.alerts : status.weather.rain;
    return [['Weather data', source === 'ok' ? 'Available' : source === 'not_covered' ? 'Not covered' : 'Waiting', source === 'ok' ? undefined : 'wait']];
  }
  if (t.type === 'now_playing' && t.entity_id !== undefined) {
    const now = playerSummary(haPlayer);
    return [['Player now', now.text, now.live ? 'live' : 'wait'], ['Matches now', matchesNowHa(t.apps, haPlayer) ? 'Yes' : 'No']];
  }
  if (t.type === 'now_playing') {
    if (!atv) return [['Apple TV now', '—']];
    const now = playingSummary(atv);
    return [['Apple TV now', now.text, now.live ? 'live' : 'wait'], ['Matches now', matchesNow(t, atv) ? 'Yes' : 'No']];
  }
  if (!draft.enabled) return [['Next', 'Off']];
  if (changes > 0 || !original.id) return [['Next', 'After you save']];
  const at = status.rules.find((o) => o.rule_id === original.id)?.at;
  return [['Next', at ? fmtAtDay(at, now, tz) : '—']];
}
