// Now Playing from a Home Assistant media player: the backend selector shared by the source and
// rule editors, the live player hook, the player picker and the rule's app chips. Styling and
// wiring, so a TDD exception; the logic is in haPlayerModel.ts.
import { useEffect, useId, useRef, useState } from 'preact/hooks';
import type { Api, HaEntity, HaPlayer, NowPlayingTrigger } from '../api';
import { BACKENDS, MAX_TRIGGER_APPS, MEDIA_PLAYER_DOMAIN, appOptions, validPlayerId, type Backend } from '../haPlayerModel';
import { STATUS_POLL_MS } from '../hooks';
import { EntityPicker } from './EntityPicker';
import { Icon } from './ui';

export function BackendSeg({ value, onChange }: { readonly value: Backend; readonly onChange: (b: Backend) => void }) {
  return (
    <li class="kind-row">
      <div class="seg" role="radiogroup" aria-label="Player">
        {BACKENDS.map(([b, label]) => (
          <label key={b}>
            <input type="radio" name="np-backend" value={b} checked={value === b} onChange={() => onChange(b)} />
            <span>{b === 'ha' ? Icon.speaker() : Icon.box()}{label}</span>
          </label>
        ))}
      </div>
    </li>
  );
}

/** A configured player's live state, refreshed while the page is visible; null until it is saved
 * (the director answers only for players a saved source or rule names) or while it loads. */
export function useHaPlayer(api: Api, entityId: string, version: string | number = 0): HaPlayer | null {
  const [player, setPlayer] = useState<HaPlayer | null>(null);
  useEffect(() => {
    setPlayer(null);
    if (!validPlayerId(entityId)) return undefined;
    let live = true;
    const load = () => {
      if (document.visibilityState !== 'visible') return;
      api.haPlayer(entityId).then((p) => live && setPlayer(p), () => live && setPlayer(null));
    };
    load();
    const id = setInterval(load, STATUS_POLL_MS);
    return () => {
      live = false;
      clearInterval(id);
    };
  }, [api, entityId, version]);
  return player;
}

export interface HaPlayerPickProps {
  readonly api: Api;
  readonly entityId: string;
  readonly entity: HaEntity | null;
  readonly invalid: boolean;
  readonly labelledBy: string;
  readonly onPick: (entity: HaEntity) => void;
}

export function HaPlayerPick({ api, entityId, entity, invalid, labelledBy, onPick }: HaPlayerPickProps) {
  return (
    <EntityPicker api={api} entity={entity} entityId={entityId} invalid={invalid} labelledBy={labelledBy}
      domain={MEDIA_PLAYER_DOMAIN} showState placeholder="Pick a media player" lead={<span class="tile">{Icon.speaker()}</span>}
      onPick={onPick} />
  );
}

interface HaAppSelectProps {
  readonly trigger: NowPlayingTrigger;
  readonly player: HaPlayer | null;
  readonly onChange: (t: NowPlayingTrigger) => void;
}

/** The rule's apps for an HA player: chips, and the apps seen playing on it to pick from. */
export function HaAppSelect({ trigger, player, onChange }: HaAppSelectProps) {
  const uid = useId();
  const [q, setQ] = useState('');
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const atCap = trigger.apps.length >= MAX_TRIGGER_APPS;
  const options = appOptions(player, trigger.apps, q);
  const nameOf = (v: string) => player?.apps.find((a) => a.bundle_id === v)?.name ?? v;
  useEffect(() => {
    if (!open) return undefined;
    const outside = (e: PointerEvent) => {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);
  const toggle = (v: string) => onChange({
    ...trigger, apps: trigger.apps.includes(v) ? trigger.apps.filter((a) => a !== v) : [...trigger.apps, v],
  });
  const choose = (v: string) => (trigger.apps.includes(v) || !atCap) && toggle(v);
  return (
    <li class="stack">
      <span class="label-line"><span class="k" id={`${uid}-label`}>Apps</span>
        <span class="apps-hint">{trigger.apps.length ? `${trigger.apps.length} chosen` : 'Any app'}</span></span>
      <div class="combo" ref={wrap} onKeyDown={(e) => e.key === 'Escape' && setOpen(false)}>
        <div class="chips-box">
          {trigger.apps.length ? trigger.apps.map((v) => (
            <span class="chip" key={v} title={v}>{nameOf(v)}
              <button type="button" aria-label={`Remove ${nameOf(v)}`} onClick={() => toggle(v)}>{Icon.x()}</button></span>
          )) : <span class="any">Any app</span>}
          <input type="search" role="combobox" aria-expanded={open} aria-controls={`${uid}-list`} aria-labelledby={`${uid}-label`}
            placeholder={player?.apps.length ? 'Add an app' : 'Type an app name, then Enter'} autocomplete="off" value={q}
            onFocus={() => setOpen(true)} onInput={(e) => { setQ(e.currentTarget.value); setOpen(true); }}
            onKeyDown={(e) => {
              const v = q.trim();
              if (e.key === 'Enter' && v) { e.preventDefault(); if (!trigger.apps.includes(v)) choose(v); setQ(''); }
            }} />
        </div>
        {open && options.length ? (
          <ul class="options options--multi" id={`${uid}-list`} role="listbox" aria-multiselectable="true" aria-label="Apps seen on this player">
            {options.map((a) => (
              <li key={a.bundle_id} role="option" aria-selected={trigger.apps.includes(a.bundle_id)} tabIndex={0}
                onPointerDown={(e) => e.preventDefault()} onClick={() => choose(a.bundle_id)}
                onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); choose(a.bundle_id); } }}>
                <span class="check">{Icon.check()}</span>
                <span class="grow"><b>{a.name}</b>{a.name !== a.bundle_id ? <span class="mono">{a.bundle_id}</span> : null}</span>
              </li>
            ))}
          </ul>
        ) : null}
      </div>
      <p class="apps-hint">Apps seen playing on this player since the director started. A rule matches the app’s id or its name.</p>
    </li>
  );
}
