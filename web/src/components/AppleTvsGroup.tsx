// Settings → Apple TVs: each paired Apple TV with its status
// and what it's playing, Re-pair, Pair app list and Remove; Add Apple TV below. These act at once,
// outside the save bar. Styling, so a TDD exception; the words come from atvModel.ts.
import { useState } from 'preact/hooks';
import { AppleTvInUseError, ApiError, type Api, type AppleTv, type AppleTvList } from '../api';
import { metaLine, removeNote, type RemoveNoteView } from '../atvModel';
import { hashFor } from '../navigation';
import { AtvStatus, NowLine, TextParts } from './AppleTv';
import { Button, Icon } from './ui';

export interface AppleTvsGroupProps {
  readonly api: Api;
  readonly list: AppleTvList | null;
  readonly reload: () => Promise<void>;
}

interface OpenNote {
  readonly id: string;
  readonly note: RemoveNoteView;
}

const repairHref = (id: string) => hashFor({ page: 'apple-tv', mode: 'repair', id });
const appListHref = (id: string) => hashFor({ page: 'apple-tv', mode: 'companion', id });

function RowNote({ note, busy, onCancel, onRemove }: {
  readonly note: RemoveNoteView; readonly busy: boolean; readonly onCancel: () => void; readonly onRemove: () => void;
}) {
  return (
    <div class={`row-note${note.blocked ? ' row-note--danger' : ''}`} role="alert">
      {note.blocked ? Icon.alert() : Icon.info()}
      <div><strong>{note.title}</strong><TextParts parts={note.parts} />
        {note.blocked ? null : (
          <div class="notice__actions" style={{ gridColumn: 'auto' }}>
            <Button small label="Cancel" disabled={busy} onClick={onCancel} />
            <button class="btn btn--danger btn--small" type="button" disabled={busy} onClick={onRemove}>Remove</button>
          </div>
        )}
      </div>
    </div>
  );
}

interface RowProps {
  readonly atv: AppleTv;
  readonly note: RemoveNoteView | null;
  readonly busy: boolean;
  readonly onAskRemove: () => void;
  readonly onCancel: () => void;
  readonly onRemove: () => void;
}

function Row({ atv, note, busy, onAskRemove, onCancel, onRemove }: RowProps) {
  const meta = metaLine(atv);
  const repair = atv.status === 'needs_repair';
  return (
    <li class={`atv-row${repair ? ' is-error' : ''}`}>
      <span class="tile">{Icon.box()}</span>
      <span class="atv-row__body"><b>{atv.name}</b>
        <span>{meta.text}{meta.appListMissing ? <> · <span class="is-warn">App list not paired</span></> : null}</span></span>
      <AtvStatus atv={atv} />
      <NowLine atv={atv} />
      <span class="atv-row__actions">
        {meta.appListMissing && !repair ? <a class="btn btn--small" href={appListHref(atv.id)}>Pair app list</a> : null}
        <a class={`btn btn--small${repair ? ' btn--primary' : ''}`} href={repairHref(atv.id)}>{Icon.refresh()}Re-pair</a>
        <Button small label="Remove" disabled={busy} onClick={onAskRemove} />
      </span>
      {note ? <RowNote note={note} busy={busy} onCancel={onCancel} onRemove={onRemove} /> : null}
    </li>
  );
}

const ADD_HREF = hashFor({ page: 'apple-tv', mode: 'add' });

export function AppleTvsGroup({ api, list, reload }: AppleTvsGroupProps) {
  const [open, setOpen] = useState<OpenNote | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const remove = async (atv: AppleTv) => {
    setBusy(true);
    setProblem(null);
    try {
      await api.removeAppleTv(atv.id);
      setOpen(null);
      await reload();
    } catch (e) {
      if (e instanceof AppleTvInUseError) {
        setOpen({ id: atv.id, note: removeNote({ ...atv, used_by: { sources: e.sources, rules: e.rules } }) });
      } else {
        setProblem(e instanceof ApiError ? e.message : 'The Apple TV couldn’t be removed. Try again in a moment.');
      }
    } finally {
      setBusy(false);
    }
  };

  const devices = list?.devices ?? [];
  const max = list?.max ?? 5;
  const full = devices.length >= max;
  const body = () => {
    if (!list) return <li><span class="k">Loading…</span></li>;
    if (!devices.length) {
      return (
        <li class="unset"><span class="tile">{Icon.box()}</span>
          <b>No Apple TVs yet</b><span>Add one to show what it’s playing on the HomeView: artwork, title and progress.</span>
          <a class="btn btn--primary" href={ADD_HREF}>{Icon.plus()}Add Apple TV</a></li>
      );
    }
    return (
      <>
        {devices.map((atv) => (
          <Row key={atv.id} atv={atv} busy={busy} note={open?.id === atv.id ? open.note : null}
            onAskRemove={() => setOpen(open?.id === atv.id ? null : { id: atv.id, note: removeNote(atv) })}
            onCancel={() => setOpen(null)} onRemove={() => void remove(atv)} />
        ))}
        <li class="atv-add">
          {full ? <button class="btn btn--small" type="button" disabled>{Icon.plus()}Add Apple TV</button>
            : <a class="btn btn--small" href={ADD_HREF}>{Icon.plus()}Add Apple TV</a>}
          <span>{full ? `You’ve reached ${max} Apple TVs.` : `${devices.length} of ${max}`}</span>
        </li>
      </>
    );
  };
  const foot = devices.length
    ? 'The director only watches what’s playing; it never controls the Apple TV. An Apple TV that’s asleep reconnects on its own when it wakes.'
    : 'You’ll type two short codes from the Apple TV’s screen. The director only watches what’s playing; it never controls the Apple TV.';
  return (
    <section class="group" aria-labelledby="g-apple-tvs">
      <h2 class="group__label" id="g-apple-tvs">Apple TVs</h2>
      {problem ? <div class="notice notice--error" role="alert">{Icon.alert()}<div><strong>That didn’t work</strong>{problem}</div></div> : null}
      <ul class="list surface">{body()}</ul>
      {list ? <p class="group__foot">{foot}</p> : null}
    </section>
  );
}
