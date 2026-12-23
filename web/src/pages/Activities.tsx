// Live activities in priority order: the first active one shows as an island beside the header clock, the next as a
// compact pill beside it (rotating through the rest).
// One form with a save bar: reorder, enable, entity, template options and an optional condition.
import { useEffect, useState } from 'preact/hooks';
import type { Activity, ActivityTemplateType, HaEntity } from '../api';
import {
  isBuiltInNowPlaying, isBuiltInRain, isBuiltInScore, MAX_ACTIVITIES, MAX_COMPACT_ROTATE_S, MIN_COMPACT_ROTATE_S, TEMPLATE_LABELS, compactRotateOf, validateCompactRotate, activityErrorsFromServer, addActivity, emptyActivity, moveActivity, newRow, removeActivity,
  rowsOf, setTemplateType, toActivityPayload, validateAll,
} from '../activitiesForm';
import { countChanges } from '../changes';
import { ConditionFields, RainSource, ScoreSource, SportsTeamFields, TemplateFields } from '../components/ActivityFields';
import { OpenMeteoCredit } from '../components/WeatherGroup';
import { EntityPicker } from '../components/EntityPicker';
import { Icon } from '../components/ui';
import { GalleryButton, ListHead } from '../components/v3';
import { fmtTime } from '../format';
import { ConflictNotice, ErrorSummary, GroupFoot, SaveBar, useEditorSave, type EditorProps } from './common';

export interface ActivitiesPageProps extends EditorProps {
  readonly entities: Readonly<Record<string, HaEntity>>;
  readonly openGallery: () => void;
}

const pick = (r: EditorProps['loaded']): readonly Activity[] => r.settings.activities ?? [];
const TEMPLATE_TYPES = Object.keys(TEMPLATE_LABELS) as ActivityTemplateType[];

export function ActivitiesPage({ api, loaded, onSaved, onDirtyChange, entities, openGallery }: ActivitiesPageProps) {
  const [original, setOriginal] = useState(() => pick(loaded));
  // The draft is rows: each keeps its key through reorders, so a picker's state stays with its activity.
  const [rows, setRows] = useState(() => rowsOf(original));
  const draft = rows.map((r) => r.activity);
  const setDraft = (list: readonly Activity[]) => setRows(rowsOf(list));
  const [picked, setPicked] = useState<Readonly<Record<string, HaEntity>>>({});
  const [tried, setTried] = useState(false);
  const [savedAt, setSavedAt] = useState<string | null>(null);
  const save = useEditorSave(api, loaded, onSaved);
  const [savedRotate, setSavedRotate] = useState(() => compactRotateOf(loaded.settings));
  const [rotate, setRotate] = useState(savedRotate);
  const changes = countChanges(original, draft) + (rotate === savedRotate ? 0 : 1);
  const known = (id: string): HaEntity | null => picked[id] ?? entities[id] ?? null;

  useEffect(() => onDirtyChange(changes > 0), [changes, onDirtyChange]);
  useEffect(() => () => onDirtyChange(false), [onDirtyChange]);

  const rotateError = validateCompactRotate(rotate);
  const clientErrors = tried ? { ...validateAll(draft), ...(rotateError ? { compact_rotate_s: rotateError } : {}) } : {};
  const errors = { ...clientErrors, ...save.fields };
  const errorCount = Object.keys(errors).length;
  const replace = (i: number, next: Activity) => setRows(rows.map((r, j) => (j === i ? { ...r, activity: next } : r)));

  const submit = async (e?: Event) => {
    e?.preventDefault();
    setTried(true);
    if (Object.keys(validateAll(draft)).length || rotateError) return;
    const res = await save.save((base) => ({ ...base, activities: draft.map(toActivityPayload), compact_rotate_s: rotate }));
    if (!res) return;
    setOriginal(pick(res));
    setDraft(pick(res));
    setSavedRotate(compactRotateOf(res.settings));
    setRotate(compactRotateOf(res.settings));
    setTried(false);
    setSavedAt(fmtTime(new Date().toISOString(), loaded.info.location.tz));
  };
  const discardMine = () => {
    if (save.conflict) {
      setOriginal(pick(save.conflict));
      setDraft(pick(save.conflict));
      setSavedRotate(compactRotateOf(save.conflict.settings));
      setRotate(compactRotateOf(save.conflict.settings));
    }
    save.dismiss();
  };

  const full = draft.length >= MAX_ACTIVITIES;
  const add = (
    <div class="btn-row">
      <GalleryButton onOpen={openGallery} />
      <button class="btn btn--primary" type="button" disabled={full} title={full ? `You’ve reached ${MAX_ACTIVITIES} activities.` : undefined}
        onClick={() => setRows(addActivity(rows, newRow(emptyActivity())))}>{Icon.plus()}Add activity</button>
    </div>
  );

  return (
    <>
      <ListHead title="Activities" sub="A live activity shows beside the clock while it’s active. The top one that’s active shows as the island, and the next one beside it; the rest take turns." action={add} />
      <form class="settings__form" novalidate onSubmit={submit}>
        {save.conflict ? <ConflictNotice busy={save.saving} onKeepMine={() => void submit()} onDiscardMine={discardMine} /> : null}
        {save.problem ? <div class="notice notice--error" role="alert"><div><strong>That didn’t work</strong>{save.problem}</div></div> : null}
        <ErrorSummary count={errorCount} />
        {draft.length === 0 ? (
          <div class="empty surface">
            <h2>No activities yet</h2>
            <p>An activity puts a Home Assistant value beside the clock: a garage door left open, rain on the way, a live score. Until you add one, the header is just the clock.</p>
            <button class="btn btn--primary" type="button" onClick={openGallery}>{Icon.plus()}Add from gallery</button>
          </div>
        ) : null}
        {rows.map(({ key, activity }, i) => {
          const id = `act-${i}`;
          const own = activityErrorsFromServer(errors, i);
          const entity = known(activity.entity);
          const builtInRain = isBuiltInRain(activity); // the built-in weather source, not Home Assistant
          const builtInScore = isBuiltInScore(activity); // a team on ESPN's scoreboard, not a Home Assistant entity
          const builtInPlayer = isBuiltInNowPlaying(activity); // a built-in player, picked in the setup gallery
          const fixedEntity = activity.template.type === 'alert' || activity.template.type === 'calendar' || builtInRain || builtInScore || builtInPlayer; // alerts read the National Weather Service
          const watched = activity.active_when ? known(activity.active_when.entity_id) : null;
          return (
            <section class="group" key={key} aria-labelledby={`${id}-title`}>
              <h2 class="group__label" id={`${id}-title`}>{i + 1}. {activity.name.trim() || 'New activity'}</h2>
              <ul class={`list surface${activity.enabled ? '' : ' is-off'}`}>
                <li>
                  <label class="k" for={`${id}-name`}>Name</label>
                  <span>
                    <input class="text" id={`${id}-name`} type="text" autocomplete="off" maxlength={60} value={activity.name}
                      aria-invalid={own.name ? 'true' : undefined} onInput={(e) => replace(i, { ...activity, name: e.currentTarget.value })} />
                  </span>
                </li>
                {fixedEntity ? null : (
                  <li class="stack">
                    <span class="k" id={`${id}-entity`}>Home Assistant entity</span>
                    <EntityPicker api={api} entity={entity} entityId={activity.entity} invalid={Boolean(own.entity)} labelledBy={`${id}-entity`}
                      onPick={(e) => {
                        setPicked({ ...picked, [e.entity_id]: e });
                        replace(i, { ...activity, entity: e.entity_id });
                      }} />
                  </li>
                )}
                <li>
                  <label class="k" for={`${id}-template`}>Shows</label>
                  <span>
                    <select class="select" id={`${id}-template`} value={activity.template.type}
                      onChange={(e) => replace(i, setTemplateType(activity, e.currentTarget.value as ActivityTemplateType))}>
                      {/* Now playing needs a player, which only the gallery picks: it is listed for an activity that already has one. */}
                      {TEMPLATE_TYPES.filter((t) => t !== 'now_playing' || builtInPlayer).map((t) => <option key={t} value={t}>{TEMPLATE_LABELS[t]}</option>)}
                    </select>
                  </span>
                </li>
                {activity.template.type === 'rain' ? <RainSource id={id} activity={activity} onChange={(next) => replace(i, next)} /> : null}
                {activity.template.type === 'score' ? <ScoreSource id={id} activity={activity} onChange={(next) => replace(i, next)} /> : null}
                {builtInScore ? <SportsTeamFields api={api} id={id} activity={activity} errors={own} onChange={(next) => replace(i, next)} /> : null}
                <TemplateFields id={id} template={activity.template} builtIn={builtInRain} errors={own} onChange={(template) => replace(i, { ...activity, template })} />
                <ConditionFields api={api} id={id} activity={activity} watched={watched} errors={own}
                  onChange={(active_when) => replace(i, { ...activity, active_when })}
                  onPick={(e) => setPicked({ ...picked, [e.entity_id]: e })} />
                <li>
                  <span class="k">Enabled</span>
                  <span class="switch">
                    <input type="checkbox" role="switch" aria-label={`${activity.name || 'Activity'} enabled`} checked={activity.enabled}
                      onChange={(e) => replace(i, { ...activity, enabled: e.currentTarget.checked })} />
                    <span />
                  </span>
                </li>
                <li>
                  <span class="k">Priority</span>
                  <span class="reorder">
                    <button class="icon-btn" type="button" aria-label={`Move ${activity.name || 'activity'} up`} disabled={i === 0}
                      onClick={() => setRows(moveActivity(rows, i, i - 1))}>{Icon.up()}</button>
                    <button class="icon-btn" type="button" aria-label={`Move ${activity.name || 'activity'} down`} disabled={i === draft.length - 1}
                      onClick={() => setRows(moveActivity(rows, i, i + 1))}>{Icon.down()}</button>
                    <button class="icon-btn" type="button" aria-label={`Remove ${activity.name || 'activity'}`}
                      onClick={() => setRows(removeActivity(rows, i))}>{Icon.trash()}</button>
                  </span>
                </li>
              </ul>
              <GroupFoot error={own.form ?? own.id ?? own.entity ?? null}>
                {builtInRain ? 'Reads the forecast for your home location from Open-Meteo, or Pirate Weather if you add a key under Settings.'
                  : builtInScore ? 'Reads live scores from ESPN. The score shows while the game is on, then the final for 30 minutes.'
                  : builtInPlayer ? 'Shows what the player is playing while it plays or is paused. Add another from the setup gallery.'
                  : activity.template.type === 'calendar' ? 'Reads the calendars chosen in Settings: the next timed event today.'
                  : fixedEntity ? 'Reads National Weather Service alerts for your home location.'
                  : entity ? `Reads ${entity.name}.` : 'Pick the entity this activity reads.'}
              </GroupFoot>
            </section>
          );
        })}
        <section class="group" aria-labelledby="g-compact">
          <h2 class="group__label" id="g-compact">Two at once</h2>
          <ul class="list surface">
            <li>
              <label class="k" for="compact-rotate">Rotate the second every</label>
              <span>
                <input id="compact-rotate" type="number" inputMode="numeric" min={MIN_COMPACT_ROTATE_S} max={MAX_COMPACT_ROTATE_S}
                  aria-describedby="compact-rotate-msg" value={Number.isFinite(rotate) ? rotate : ''}
                  aria-invalid={errors.compact_rotate_s ? 'true' : undefined}
                  onInput={(e) => {
                    const raw = e.currentTarget.value;
                    setRotate(raw.trim() === '' ? Number.NaN : Number(raw));
                  }} /> s
              </span>
            </li>
          </ul>
          <GroupFoot id="compact-rotate-msg" error={errors.compact_rotate_s ?? null}>
            With two or more active, the next one shows as a small pill beside the island. With three or more it takes turns. Several weather alerts in the island take turns at the same interval. {MIN_COMPACT_ROTATE_S} to {MAX_COMPACT_ROTATE_S} seconds.
          </GroupFoot>
        </section>
        <p class="group__foot">{draft.length} of {MAX_ACTIVITIES} activities. Changes apply to the display as soon as they’re saved.</p>
        {draft.some(isBuiltInRain) ? <p class="group__foot"><OpenMeteoCredit /></p> : null}
        <SaveBar changes={changes} saving={save.saving} label="Save changes" savedAt={savedAt}
          onDiscard={() => {
            setDraft(original);
            setRotate(savedRotate);
            setTried(false);
            save.dismiss();
          }} />
      </form>
    </>
  );
}
