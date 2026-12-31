// One source. A Stream | Card | Now Playing switch picks the kind: a stream has a URL
// and the v2 crop layout; a card has the card groups and a preview aside; Now Playing has an Apple
// TV pick list and a preview aside. The draft keeps every kind's values until save, and only the
// chosen kind is sent.
import { Fragment } from 'preact';
import { useEffect, useMemo, useState } from 'preact/hooks';
import type { JSX } from 'preact';
import type { AppleTv, Rule, RulesSettings, SourceKind } from '../api';
import { cardEntityIds } from '../cardForm';
import { cardSourceFoot } from '../cardText';
import { countChanges } from '../changes';
import { CardForm } from '../components/CardForm';
import { CardPreview } from '../components/CardPreview';
import { CropEditor } from '../components/CropEditor';
import { EntityPicker } from '../components/EntityPicker';
import { BackendSeg, HaPlayerPick, useHaPlayer } from '../components/HaPlayerFields';
import { AppleTvPicker, NowPlayingPreview } from '../components/NowPlayingSource';
import { Button, Icon, Notice } from '../components/ui';
import { BackLink } from '../components/v3';
import { fullHeight, validateCrop, type Square } from '../crop/math';
import { fmtTime } from '../format';
import type { FrameState } from '../frames';
import { useLiveEntities } from '../hooks';
import { NEW_ID } from '../navigation';
import { emptySource, setKind, sourceErrorsFromServer, streamKind, toDraft, toSourcePayload, validateSource, type HeaderPosition, type SourceDraft, type StreamVideo } from '../sourceForm';
import { mapKeyMissing, tilesDraft } from '../tilesForm';
import { upsertItem, asNew } from '../upsert';
import { ConflictNotice, DeletedNotice, ErrorSummary, GroupFoot, SaveBar, useEditorSave, type EditorProps } from './common';

export interface SourceEditorProps extends EditorProps {
  readonly id: string;
  /** A new source starts as Now Playing for this Apple TV (from Add Apple TV's Done). */
  readonly appleTv: string | null;
  /** Null while GET /api/apple-tvs loads. */
  readonly appleTvs: readonly AppleTv[] | null;
}

const FALLBACK_CROP: Square = { x: 0, y: 0, size: 1080 };
const IDLE: FrameState = { phase: 'idle' };
const URL_HINT = 'http, https, rtsp or rtsps. RTSP streams are pulled over TCP.';
const CAMERA_HINT = 'Any Home Assistant camera, pulled through Home Assistant. A camera that only gives snapshots plays at a few frames a second.';
const HEADER_POSITIONS: readonly [HeaderPosition, string][] = [['top', 'Top'], ['bottom', 'Bottom']];
const VIDEOS: readonly [StreamVideo, string][] = [['url', 'Stream URL'], ['camera', 'Camera entity']];

/** What a stream's frame is grabbed from: its URL or its camera entity. */
const videoKey = (d: SourceDraft): string => (d.video === 'camera' ? d.cameraEntity : d.url.trim());

/** The overlay's errors as the card form names them (`overlay.card.title` → `card.title`). */
const overlayErrors = (errors: Readonly<Record<string, string>>): Record<string, string> =>
  Object.fromEntries(Object.entries(errors).filter(([k]) => k.startsWith('overlay.')).map(([k, v]) => [k.slice('overlay.'.length), v]));
const KINDS: ReadonlyArray<readonly [SourceKind, string, () => JSX.Element]> = [
  ['stream', 'Stream', Icon.video], ['card', 'Card', Icon.card], ['now_playing', 'Now Playing', Icon.nowPlaying],
];
const KIND_FOOT: Readonly<Partial<Record<SourceKind, string>>> = {
  now_playing: 'Drawn by the director from what an Apple TV or Home Assistant media player is playing. It has no stream URL and no crop.',
};
const GONE_WITH: Readonly<Record<SourceKind, string>> = {
  stream: 'Its URL and crop go with it.', card: 'Its card goes with it.', now_playing: 'Its Apple TV stays paired.',
};

const newDraft = (appleTv: string | null): SourceDraft =>
  (appleTv ? { ...emptySource(), kind: 'now_playing', deviceId: appleTv } : emptySource());

const RuleLinks = ({ rules }: { readonly rules: readonly Rule[] }) => (
  <>{rules.map((r, i) => <Fragment key={r.id}>{i === 0 ? '' : i === rules.length - 1 ? ' and ' : ', '}<a href={`#/rules/${r.id}`}>{r.name}</a></Fragment>)}</>
);

interface DeleteProps {
  readonly draft: SourceDraft;
  readonly name: string;
  readonly users: readonly Rule[];
  readonly busy: boolean;
  readonly onDelete: () => void;
}

function DeleteSource({ draft, name, users, busy, onDelete }: DeleteProps) {
  const [confirm, setConfirm] = useState(false);
  return (
    <section class="group" aria-labelledby="g-delete">
      <h2 class="visually-hidden" id="g-delete">Delete</h2>
      <ul class="list surface">
        <li class="danger-row">
          <span class="k">Delete this source</span>
          <button class="btn btn--danger btn--small" type="button" aria-describedby="delete-msg" disabled={users.length > 0}
            aria-expanded={confirm} onClick={() => setConfirm(true)}>Delete source</button>
        </li>
      </ul>
      {confirm && users.length === 0 ? (
        <div class="notice notice--error" role="alertdialog" aria-label={`Delete ${name}`} style={{ marginTop: 'var(--s-3)' }}>
          {Icon.alert()}
          <div><strong>Delete {name}?</strong>{GONE_WITH[draft.kind]} This can’t be undone.</div>
          <div class="notice__actions">
            <Button small label="Cancel" disabled={busy} onClick={() => setConfirm(false)} />
            <button class={`btn btn--danger btn--small${busy ? ' is-busy' : ''}`} type="button" disabled={busy} onClick={onDelete}>Delete source</button>
          </div>
        </div>
      ) : (
        <p class="group__foot" id="delete-msg">
          {users.length
            ? <><RuleLinks rules={users} /> {users.length > 1 ? 'play' : 'plays'} this source. Point {users.length > 1 ? 'them' : 'it'} at another source before deleting.</>
            : 'No rule uses this source.'}
        </p>
      )}
    </section>
  );
}

export function SourceEditor({ api, frames, now, status, loaded, onSaved, onDirtyChange, go, id, appleTv, appleTvs }: SourceEditorProps) {
  const isNew = id === NEW_ID;
  const found = loaded.settings.sources.find((s) => s.id === id);
  const [original, setOriginal] = useState<SourceDraft | null>(() => (isNew ? emptySource() : found ? toDraft(found) : null));
  const [draft, setDraft] = useState<SourceDraft | null>(() => (isNew ? newDraft(appleTv) : original));
  const [tried, setTried] = useState(false);
  const [savedAt, setSavedAt] = useState<string | null>(null);
  const [saves, setSaves] = useState(0);
  const save = useEditorSave(api, loaded, onSaved);
  const tz = loaded.info.location.tz;
  const changes = draft && original ? countChanges(original, draft) : 0;
  const lookups = useMemo(() => (draft?.kind === 'card' ? cardEntityIds(draft.card)
    : draft?.kind === 'now_playing' && draft.npBackend === 'ha' && draft.entityId ? [draft.entityId]
      : draft?.kind === 'stream' ? [...(draft.video === 'camera' && draft.cameraEntity ? [draft.cameraEntity] : []),
        ...(draft.overlayOn ? cardEntityIds(draft.overlay) : [])] : []), [draft]);
  const savedPlayer = original?.kind === 'now_playing' && original.id && original.npBackend === 'ha' ? original.entityId : '';
  const haPlayer = useHaPlayer(api, savedPlayer, saves);
  const { entities, record: recordPick } = useLiveEntities(api, lookups, status.ha, saves);
  const isStream = original?.kind === 'stream' && original.id !== null;

  useEffect(() => onDirtyChange(changes > 0), [changes, onDirtyChange]);
  useEffect(() => () => onDirtyChange(false), [onDirtyChange]);
  useEffect(() => {
    if (isStream && original?.id) frames.ensure(original.id);
  }, [isStream, original?.id, frames]);

  if (!draft || !original) {
    return (
      <>
        <div class="page-head"><BackLink href="#/sources" label="Sources" /><h1>Source not found</h1></div>
        <Notice tone="error" title="This source doesn’t exist">It may have been deleted on another device. <a href="#/sources">Back to Sources</a></Notice>
      </>
    );
  }

  const isCard = draft.kind === 'card';
  const isEvent = isCard && draft.card.layout === 'event'; // never has a clock, and reads only its player
  const isNowPlaying = draft.kind === 'now_playing';
  const hasAside = isCard || isNowPlaying;
  const frame = isStream && original.id ? frames.get(original.id) : IDLE;
  const lastSize = frame.phase === 'ready' ? frame.size : frame.phase === 'loading' || frame.phase === 'failed' ? frame.lastSize : null;
  const size = lastSize ?? (isStream && original.id ? loaded.info.frame_sizes[original.id] ?? null : null);
  const crop = draft.crop ?? (size ? fullHeight(size) : FALLBACK_CROP);
  // Deleted on another tab or device (seen after a 409 reloads the latest settings).
  const deletedElsewhere = !isNew && !loaded.settings.sources.some((s) => s.id === id);
  const index = isNew ? loaded.settings.sources.length : loaded.settings.sources.findIndex((s) => s.id === id);
  const cropProblem = draft.kind === 'stream' && draft.crop && size ? validateCrop(draft.crop, size) : null;
  const errors: Readonly<Record<string, string>> = {
    ...(tried ? validateSource(draft) : {}),
    ...(tried && cropProblem ? { crop: cropProblem } : {}),
    ...sourceErrorsFromServer(save.fields, index),
  };
  const errorCount = Object.keys(errors).length;
  const cropError = Object.entries(errors).filter(([k]) => k === 'crop' || k.startsWith('crop.')).map(([, v]) => v).join(' ') || null;
  const users = loaded.settings.rules.filter((r) => r.source_id === original.id);
  const camera = draft.video === 'camera';
  const kind = streamKind(draft.url.trim());
  const videoErrors = validateSource({ ...draft, kind: 'stream' });
  const videoBad = videoKey(draft) !== '' && ('url' in videoErrors || 'camera_entity' in videoErrors);
  const videoChanged = isStream && (draft.video !== original.video || videoKey(draft) !== videoKey(original));
  const keyMissing = mapKeyMissing(tilesDraft(loaded.settings.map_tiles), loaded.info.map_key_from_env);
  const output = loaded.info.output_size;
  const set = (patch: Partial<SourceDraft>) => setDraft({ ...draft, ...patch });

  const empty = videoBad
    ? camera
      ? { title: 'Can’t grab a frame', body: 'Pick a camera entity first.', meta: <span class="meta--error">No frame</span> }
      : { title: 'Can’t grab a frame', body: 'Fix the stream URL first. The director only reads http, https, rtsp and rtsps.', meta: <span class="meta--error">No frame</span> }
    : !isStream
      ? { title: 'No frame yet', body: 'Save the source and the director grabs a frame from it so you can choose the square.', meta: 'Waiting for the first save' }
      : videoChanged
        ? camera
          ? { title: 'New camera', body: 'Save the source and the director grabs a snapshot from the camera.', meta: 'Waiting for save' }
          : { title: 'New stream URL', body: 'Save the source and the director grabs a frame from the new URL.', meta: 'Waiting for save' }
        : null;

  const apply = (payload: ReturnType<typeof toSourcePayload>) => (base: RulesSettings): RulesSettings => {
    const out = upsertItem(base.sources, payload);
    if (out.kind === 'deleted') throw new Error('This source was deleted elsewhere.');
    return { ...base, sources: out.items };
  };
  const submit = async (e?: Event, saveAsNew = false) => {
    e?.preventDefault();
    if (deletedElsewhere && !saveAsNew) return;
    setTried(true);
    if (Object.keys(validateSource(draft)).length || cropProblem) return;
    const payload = saveAsNew ? asNew(toSourcePayload(draft)) : toSourcePayload(draft);
    const res = await save.save(apply(payload));
    if (!res) return;
    if (isNew || saveAsNew) {
      const before = new Set(loaded.settings.sources.map((s) => s.id));
      const added = res.settings.sources.find((s) => !before.has(s.id));
      go(added?.id ? `#/sources/${added.id}` : '#/sources');
      return;
    }
    const saved = res.settings.sources.find((s) => s.id === id) ?? payload;
    if (saved.id && (saved.kind !== 'stream' || videoChanged || original.kind !== saved.kind)) {
      frames.drop(saved.id);
      if (saved.kind === 'stream') void frames.grab(saved.id);
    }
    const next = toDraft(saved);
    setOriginal(next);
    setDraft(next);
    setTried(false);
    setSaves((n) => n + 1);
    setSavedAt(fmtTime(new Date().toISOString(), tz));
  };
  const discard = () => {
    setDraft(original);
    setTried(false);
    save.dismiss();
  };
  const discardMine = () => {
    const latest = save.conflict?.settings.sources.find((s) => s.id === id);
    save.dismiss();
    if (!latest && !isNew) return go('#/sources');
    if (latest) {
      setOriginal(toDraft(latest));
      setDraft(toDraft(latest));
    } else discard();
  };
  const remove = async () => {
    const res = await save.save((base) => ({ ...base, sources: base.sources.filter((s) => s.id !== id) }));
    if (!res) return;
    if (original.id) frames.drop(original.id);
    go('#/sources');
  };

  const savedCard = original.kind === 'card' && original.id ? original : null;
  const savedNowPlaying = original.kind === 'now_playing' && original.id ? original : null;
  const lede = isCard ? 'Name it, then choose what the card shows.'
    : isNowPlaying ? 'Name it, then pick the Apple TV.' : 'Name it, choose its video, then set the crop.';
  return (
    <>
      <div class="page-head">
        <BackLink href="#/sources" label="Sources" />
        <h1>{isNew ? 'New source' : original.name}</h1>
        <p>
          {isNew ? lede
            : users.length ? <>Used by <RuleLinks rules={users} />.</> : 'Not used by any rule yet.'}
        </p>
      </div>
      <div class={hasAside ? 'editor' : 'editor editor--single'}>
        <form class={hasAside ? 'editor__form' : 'source-edit'} novalidate onSubmit={submit}>
          {deletedElsewhere ? (
            <DeletedNotice noun="source" busy={save.saving} onSaveAsNew={() => void submit(undefined, true)} onDiscard={() => go('#/sources')} />
          ) : save.conflict ? <ConflictNotice busy={save.saving} onKeepMine={() => void submit()} onDiscardMine={discardMine} /> : null}
          {save.problem ? <Notice tone="error" title="Couldn’t save">{save.problem}</Notice> : null}
          <ErrorSummary count={errorCount} />

          <section class="group" aria-labelledby="g-source">
            <h2 class="group__label" id="g-source">Source</h2>
            <ul class="list surface">
              <li class="name-row">
                <label class="k" for="name">Name</label>
                <input class="text" id="name" type="text" autocomplete="off" maxlength={40} placeholder={isCard ? 'Delivery' : isNowPlaying ? 'Now Playing' : 'Living room cam'} aria-describedby="name-msg"
                  value={draft.name} aria-invalid={'name' in errors || undefined} onInput={(e) => set({ name: e.currentTarget.value })} />
              </li>
              <li class="kind-row">
                <div class="seg" role="radiogroup" aria-label="Kind">
                  {KINDS.map(([value, label, icon]) => (
                    <label key={value}>
                      <input type="radio" name="kind" value={value} checked={draft.kind === value} onChange={() => setDraft(setKind(draft, value))} />
                      <span>{icon()}{label}</span>
                    </label>
                  ))}
                </div>
              </li>
              {isEvent ? null : <li>
                <label class="k" for="clock-on">Show clock</label>
                <span class="switch">
                  <input type="checkbox" role="switch" id="clock-on" checked={draft.clock}
                    onChange={(e) => set({ clock: e.currentTarget.checked })} />
                  <span />
                </span>
              </li>}
            </ul>
            {errors.name ? <GroupFoot id="name-msg" error={errors.name} /> : null}
            {isEvent ? <p class="group__foot">An event card is drawn by the director. It has no stream URL and no crop.</p>
              : isCard ? <p class="group__foot">{cardSourceFoot(draft.card.layout)}</p>
              : KIND_FOOT[draft.kind] ? <p class="group__foot">{KIND_FOOT[draft.kind]}</p> : null}
          </section>

          {isNowPlaying ? (
            <>
              <section class="group" aria-labelledby="g-player">
                <h2 class="group__label" id="g-player">Player</h2>
                <ul class="list surface" style={draft.npBackend === 'ha' ? { overflow: 'visible' } : undefined}>
                  <BackendSeg value={draft.npBackend} onChange={(npBackend) => set({ npBackend })} />
                  {draft.npBackend === 'ha' ? (
                    <li class="stack">
                      <span class="k" id="player-label">Media player</span>
                      <HaPlayerPick api={api} entityId={draft.entityId} entity={entities[draft.entityId] ?? null}
                        invalid={'now_playing.entity_id' in errors} labelledBy="player-label"
                        onPick={(e) => { recordPick(e); set({ entityId: e.entity_id }); }} />
                    </li>
                  ) : null}
                </ul>
                {draft.npBackend === 'ha' ? (
                  <GroupFoot id="player-msg" error={errors['now_playing.entity_id'] ?? null}>
                    Any Home Assistant media player: a speaker, a Cast or Plex client, a TV. No pairing needed.
                  </GroupFoot>
                ) : null}
              </section>
              {draft.npBackend === 'ha' ? null : (
                <AppleTvPicker devices={appleTvs} value={draft.deviceId} error={errors['now_playing.device_id'] ?? null}
                  onChange={(deviceId) => set({ deviceId })} />
              )}
            </>
          ) : isCard ? (
            <CardForm api={api} card={draft.card} errors={errors} entities={entities} now={now} tz={tz} mapKeyMissing={keyMissing}
              appleTvs={appleTvs} onChange={(card) => set({ card })} onPicked={recordPick} />
          ) : (
            <>
              <section class="group" aria-labelledby="g-stream">
                <h2 class="group__label" id="g-stream">Stream</h2>
                <ul class="list surface" style={camera ? { overflow: 'visible' } : undefined}>
                  <li class="kind-row">
                    <div class="seg" role="radiogroup" aria-label="Video">
                      {VIDEOS.map(([value, label]) => (
                        <label key={value}>
                          <input type="radio" name="video" value={value} checked={draft.video === value} onChange={() => set({ video: value })} />
                          <span>{value === 'camera' ? Icon.photo() : Icon.net()}{label}</span>
                        </label>
                      ))}
                    </div>
                  </li>
                  {camera ? (
                    <li class="stack">
                      <span class="k" id="camera-label">Camera</span>
                      <EntityPicker api={api} entity={entities[draft.cameraEntity] ?? null} entityId={draft.cameraEntity} domain="camera"
                        invalid={'camera_entity' in errors} labelledBy="camera-label" placeholder="Pick a camera" showState={false}
                        onPick={(e) => { recordPick(e); set({ cameraEntity: e.entity_id }); }} />
                    </li>
                  ) : (
                    <li class="stack">
                      <span style={{ display: 'flex', justifyContent: 'space-between', gap: 'var(--s-3)' }}>
                        <label class="k" for="url">Stream URL</label>
                        <span class="url-kind">{kind ? (kind.kind === 'RTSP' ? 'RTSP · TCP' : 'HLS') : ''}</span>
                      </span>
                      <input class="wide" id="url" type="url" inputmode="url" spellcheck={false} autocomplete="off" placeholder="https://… or rtsps://…"
                        aria-describedby="url-msg" value={draft.url} aria-invalid={'url' in errors || undefined} onInput={(e) => set({ url: e.currentTarget.value })} />
                    </li>
                  )}
                </ul>
                {camera
                  ? <GroupFoot id="camera-msg" error={errors.camera_entity ?? null}>{CAMERA_HINT}</GroupFoot>
                  : <GroupFoot id="url-msg" error={errors.url ?? null}>{URL_HINT}</GroupFoot>}
              </section>

              <section class="group" aria-labelledby="g-header">
                <h2 class="group__label" id="g-header">Header</h2>
                <ul class="list surface">
                  <li class="kind-row">
                    <div class="seg" role="radiogroup" aria-label="Header position">
                      {HEADER_POSITIONS.map(([value, label]) => (
                        <label key={value}>
                          <input type="radio" name="header-position" value={value} disabled={value === 'bottom' && draft.overlayOn}
                            checked={(draft.overlayOn ? 'top' : draft.headerPosition) === value}
                            onChange={() => set({ headerPosition: value })} />
                          <span>{label}</span>
                        </label>
                      ))}
                    </div>
                  </li>
                </ul>
                <p class="group__foot">
                  {draft.overlayOn
                    ? 'The progress panel takes the bottom of the frame, so the header stays at the top.'
                    : 'Which edge of the video the clock and live activities sit on.'}
                </p>
              </section>

              <section class="group" aria-labelledby="g-picture">
                <h2 class="group__label" id="g-picture">Picture</h2>
                <CropEditor frame={frame} size={size} crop={crop} output={output} tz={tz} now={now}
                  canReset={JSON.stringify(draft.crop) !== JSON.stringify(original.crop)} invalid={cropError !== null} empty={empty}
                  onChange={(c) => set({ crop: c })} onReset={() => set({ crop: original.crop })}
                  onGrab={() => original.id && void frames.grab(original.id)} />
                <GroupFoot error={cropError}>Rules that play this source use this crop from their next start.</GroupFoot>
              </section>

              <section class="group" aria-labelledby="g-overlay">
                <h2 class="group__label" id="g-overlay">Overlay card</h2>
                <ul class="list surface">
                  <li>
                    <label class="k" for="overlay-on">Progress panel</label>
                    <span class="switch">
                      <input type="checkbox" role="switch" id="overlay-on" checked={draft.overlayOn}
                        onChange={(e) => set({ overlayOn: e.currentTarget.checked })} />
                      <span />
                    </span>
                  </li>
                </ul>
                <p class="group__foot">A frosted progress panel and the clock over the video, kept current from Home Assistant.</p>
              </section>
              {draft.overlayOn ? (
                <CardForm api={api} card={draft.overlay} errors={overlayErrors(errors)} entities={entities} now={now} tz={tz}
                  mapKeyMissing={false} panel onChange={(overlay) => set({ overlay })} onPicked={recordPick} />
              ) : null}
            </>
          )}

          <SaveBar changes={changes} saving={save.saving} label="Save source" savedAt={savedAt} onDiscard={discard}
            waiting={deletedElsewhere ? 'deleted elsewhere' : draft.kind === 'stream' && frame.phase === 'loading' && !empty ? 'waiting for a frame' : null} />

          {isNew || deletedElsewhere ? null : <DeleteSource draft={original} name={original.name} users={users} busy={save.saving} onDelete={() => void remove()} />}
        </form>

        {isNowPlaying ? (
          <aside class="editor__aside" aria-label="Preview">
            <NowPlayingPreview api={api} sourceId={savedNowPlaying?.id ?? null} dirty={changes > 0} version={saves} tz={tz}
              device={appleTvs?.find((d) => d.id === savedNowPlaying?.deviceId) ?? null}
              ha={savedNowPlaying?.npBackend === 'ha' ? { name: haPlayer?.name ?? entities[savedNowPlaying.entityId]?.name ?? savedNowPlaying.entityId, player: haPlayer } : null}
              outputSize={output ? `${output.w} × ${output.h}` : '1088 × 1088'} />
          </aside>
        ) : isCard ? (
          <aside class="editor__aside" aria-label="Preview">
            <CardPreview api={api} sourceId={savedCard?.id ?? null} card={savedCard?.card ?? null} layout={draft.card.layout} dirty={changes > 0} version={saves}
              tz={tz} mapKeyMissing={keyMissing} outputSize={output ? `${output.w} × ${output.h}` : '1088 × 1088'} />
          </aside>
        ) : null}
      </div>
    </>
  );
}
