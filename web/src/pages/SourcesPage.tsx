// The source library. Delete is inline:
// an unused source confirms in a danger row note; one in use explains which rules play it.
import { Fragment } from 'preact';
import { useState } from 'preact/hooks';
import type { AppleTv, HaEntity, Rule, RulesSettingsResponse, Source } from '../api';
import { Button, Icon, Notice } from '../components/ui';
import { ListHead, Thumb } from '../components/v3';
import { cardSummary } from '../cardForm';
import { saveRulesSettings } from '../saveFlow';
import { MAX_SOURCES, streamKind } from '../sourceForm';
import type { PageCommon } from './common';

export interface SourcesPageProps extends PageCommon {
  readonly loaded: RulesSettingsResponse;
  readonly onSaved: (next: RulesSettingsResponse) => void;
  readonly reload: () => Promise<void>;
  readonly go: (hash: string) => void;
  /** Names a Now Playing source's Apple TV. */
  readonly appleTvs: readonly AppleTv[];
  /** Names an HA media player's Now Playing source. */
  readonly entities?: Readonly<Record<string, HaEntity>>;
  readonly openGallery: () => void;
}

function SourceMeta({ source, appleTvs, entities = {} }: {
  readonly source: Source; readonly appleTvs: readonly AppleTv[]; readonly entities?: Readonly<Record<string, HaEntity>>;
}) {
  if (source.kind === 'card') return <>{cardSummary(source.card)}</>;
  if (source.kind === 'now_playing') {
    const { device_id: id, entity_id: player } = source.now_playing;
    const name = player !== undefined ? entities[player]?.name ?? player : appleTvs.find((d) => d.id === id)?.name ?? id;
    return <>Now Playing · {name}</>;
  }
  const overlay = source.overlay ? ' · panel' : '';
  if (source.camera_entity) return <span class="mono">Camera · {source.camera_entity}{overlay}</span>;
  const kind = streamKind(source.url ?? '');
  if (overlay && kind) return <span class="mono">{kind.kind} · {kind.host}{overlay}</span>;
  return <span class="mono">{kind ? `${kind.kind} · ${kind.host}` : 'Unrecognised URL'}</span>;
}

/** Which row has a note open, and why. `rules` names the rules that play it (from the list, or a 409). */
type RowNote = { readonly id: string; readonly kind: 'confirm' } | { readonly id: string; readonly kind: 'blocked'; readonly rules: readonly string[] };

const usedBy = (rules: readonly Rule[], id: string | null) => rules.filter((r) => r.source_id === id);

export function SourcesPage({ api, frames, loaded, onSaved, appleTvs, entities = {}, openGallery }: SourcesPageProps) {
  const [note, setNote] = useState<RowNote | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [footer, setFooter] = useState<string | null>(null);
  const { sources, rules } = loaded.settings;
  const full = sources.length >= MAX_SOURCES;

  const remove = async (source: Source) => {
    setBusy(true);
    setProblem(null);
    try {
      const out = await saveRulesSettings(api, loaded, { ...loaded.settings, sources: sources.filter((s) => s.id !== source.id) });
      if (out.kind === 'saved') {
        onSaved(out.response);
        if (source.id) frames.drop(source.id);
        setNote(null);
        setFooter(`${source.name} deleted.`);
      } else if (out.kind === 'source_in_use') {
        setNote({ id: source.id ?? '', kind: 'blocked', rules: out.rules });
      } else if (out.kind === 'conflict') {
        onSaved(out.latest);
        setNote(null);
        setProblem('Settings changed somewhere else, so nothing was deleted. The list now shows the latest.');
      } else {
        setProblem(Object.values(out.fields).join(' '));
      }
    } catch (e) {
      setProblem(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const add = full
    ? <span class="btn btn--primary" aria-disabled="true" title={`You’ve reached ${MAX_SOURCES} sources.`}>{Icon.plus()}Add source</span>
    : <a class="btn btn--primary" href="#/sources/new">{Icon.plus()}Add source</a>;

  return (
    <>
      <ListHead title="Sources" sub="Cameras the rules can play. Each one keeps its own crop." action={add} />
      {problem ? <div style={{ marginBottom: 'var(--s-4)' }}><Notice tone="error" title="Couldn’t delete that source">{problem}</Notice></div> : null}
      {sources.length === 0 ? (
        <div class="empty surface">
          <span class="tile">{Icon.photoPlain()}</span>
          <h2>No sources yet</h2>
          <p>A source is what the HomeView shows: a camera stream (HLS over http or https, or rtsp and rtsps) or an info card drawn from Home Assistant. Add one, then point a rule at it.</p>
          <a class="btn btn--primary" href="#/sources/new">{Icon.plus()}Add source</a>
          <button class="btn btn--small" type="button" onClick={openGallery}>or start from the gallery</button>
        </div>
      ) : (
        <section class="group" aria-label="Sources">
          <ul class="rows surface">
            {sources.map((s) => {
              const users = usedBy(rules, s.id);
              const used = users.length > 0;
              const open = note?.id === s.id ? note : null;
              const onTrash = () => {
                if (!s.id) return;
                setFooter(null);
                setNote(open ? null : used ? { id: s.id, kind: 'blocked', rules: users.map((r) => r.name) } : { id: s.id, kind: 'confirm' });
              };
              return (
                <li key={s.id}>
                  <div class="row src-row">
                    <Thumb source={s} frames={frames} label={s.kind === 'stream' ? `${s.name} at its saved crop` : s.name} />
                    <div class="row__body">
                      <a class="row__title" href={`#/sources/${s.id}`}>{s.name}</a>
                      <span class="row__meta"><SourceMeta source={s} appleTvs={appleTvs} entities={entities} /></span>
                      <span class="row__meta">
                        {used ? <>Used by {users.map((r, i) => <Fragment key={r.id}>{i ? ', ' : ''}<span class="route__to">{r.name}</span></Fragment>)}</> : 'Not used by any rule'}
                      </span>
                    </div>
                    <div class="row__actions">
                      <button
                        class="icon-btn icon-btn--danger"
                        type="button"
                        aria-label={`Delete ${s.name}`}
                        aria-disabled={used || undefined}
                        aria-describedby={used ? `why-${s.id}` : undefined}
                        aria-expanded={open ? true : undefined}
                        onClick={onTrash}
                      >
                        {Icon.trash()}
                      </button>
                      <span class="row__chev" aria-hidden="true">{Icon.chevron()}</span>
                    </div>
                  </div>
                  {used ? <span class="visually-hidden" id={`why-${s.id}`}>Can’t delete while a rule uses it.</span> : null}
                  {open?.kind === 'confirm' ? (
                    <div class="row-note row-note--danger" role="alertdialog" aria-label={`Delete ${s.name}`}>
                      {Icon.alert()}
                      <div>
                        <strong>Delete {s.name}?</strong>No rule uses it. Its URL and crop go with it, and this can’t be undone.
                        <div class="notice__actions">
                          <Button small label="Cancel" disabled={busy} onClick={() => setNote(null)} />
                          <button class={`btn btn--danger btn--small${busy ? ' is-busy' : ''}`} type="button" disabled={busy} onClick={() => void remove(s)}>Delete source</button>
                        </div>
                      </div>
                    </div>
                  ) : null}
                  {open?.kind === 'blocked' ? <BlockedNote source={s} names={open.rules} rules={rules} onClose={() => setNote(null)} /> : null}
                </li>
              );
            })}
          </ul>
          <div class="rows-foot group__foot">
            <span role="status" aria-live="polite">{footer ?? 'Thumbnails show each source’s saved crop.'}</span>
            <span>{sources.length} of {MAX_SOURCES} sources</span>
          </div>
        </section>
      )}
    </>
  );
}

function BlockedNote({ source, names, rules, onClose }: {
  readonly source: Source; readonly names: readonly string[]; readonly rules: readonly Rule[]; readonly onClose: () => void;
}) {
  const first = rules.find((r) => r.name === names[0]);
  const many = names.length > 1;
  return (
    <div class="row-note" role="status">
      {Icon.info()}
      <div>
        <strong>{source.name} is in use</strong>
        {names.join(', ')} {many ? 'play' : 'plays'} it. Point {many ? 'those rules' : 'that rule'} at another source, or delete {many ? 'them' : 'the rule'}, then delete this source.
        <div class="notice__actions">
          {first ? <a class="btn btn--small" href={`#/rules/${first.id}`}>Open {first.name}</a> : null}
          <Button small label="Close" onClick={onClose} />
        </div>
      </div>
    </div>
  );
}
