// The rule editor's Now Playing trigger rows: the player backend (Apple TV or HA media player), the Apple TV
// picker, the app multi-select (chips plus a search listbox that stays open while you choose), and
// the hold and cap rows. Styling and wiring, so a TDD exception; the logic is in ruleForm.ts.
import { useEffect, useId, useRef, useState } from 'preact/hooks';
import type { Api, AppleTv, AtvApp, HaEntity, HaPlayer, NowPlayingTrigger } from '../api';
import { backendOf, switchBackend } from '../haPlayerModel';
import { BackendSeg, HaAppSelect, HaPlayerPick } from './HaPlayerFields';
import type { FieldErrors } from '../formRules';
import { hashFor } from '../navigation';
import { HeldRows } from '../pages/ruleFields';
import { MAX_TRIGGER_APPS, appChips, appOptions, appsHint, appsOffText, toggleApp, type AppChip } from '../ruleForm';
import { Icon } from './ui';

const has = (errors: FieldErrors, key: string) => key in errors;
const Mono = ({ name, lg = false }: { readonly name: string; readonly lg?: boolean }) => (
  <span class={`app-mono${lg ? ' app-mono--lg' : ''}`} aria-hidden="true">{name.charAt(0).toUpperCase()}</span>
);

/** "playing", "paused" or "idle": the state chip on the picked Apple TV. */
function stateWord(atv: AppleTv): string {
  if (atv.status !== 'connected') return atv.status === 'connecting' ? 'connecting' : 're-pair';
  const s = atv.now_playing?.play_state;
  return s === 'playing' || s === 'seeking' || s === 'loading' ? 'playing' : s === 'paused' ? 'paused' : 'idle';
}

interface DeviceComboProps {
  readonly devices: readonly AppleTv[];
  readonly value: string;
  readonly appCount: number | null;
  readonly invalid: boolean;
  readonly onPick: (id: string) => void;
}

function DeviceCombo({ devices, value, appCount, invalid, onPick }: DeviceComboProps) {
  const uid = useId();
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const picked = devices.find((d) => d.id === value) ?? null;
  useEffect(() => {
    if (!open) return undefined;
    const outside = (e: PointerEvent) => {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);
  const sub = !picked ? (value ? 'This Apple TV was removed' : null)
    : !picked.paired.companion ? 'App list not paired'
      : `${picked.model ?? 'Apple TV'}${appCount === null ? '' : ` · ${appCount} apps`}`;
  return (
    <div class="combo" ref={wrap} onKeyDown={(e) => e.key === 'Escape' && setOpen(false)}>
      <button class="combo__picked" type="button" aria-haspopup="listbox" aria-expanded={open} aria-controls={`${uid}-list`}
        aria-labelledby={`dev-label ${uid}-picked`} aria-invalid={invalid || undefined} onClick={() => setOpen(!open)}>
        <span class="tile">{Icon.box()}</span>
        <span class="grow" id={`${uid}-picked`}>{picked?.name ?? (value || 'Pick an Apple TV')}{sub ? <small class="secondary">{sub}</small> : null}</span>
        {picked ? <span class="state-chip" title="Now">{stateWord(picked)}</span> : null}
        <span class="caret-ic">{Icon.caret()}</span>
      </button>
      {open ? (
        <ul class="options" id={`${uid}-list`} role="listbox" aria-label="Apple TVs">
          {devices.map((d) => (
            <li key={d.id} role="option" aria-selected={d.id === value} tabIndex={0}
              onClick={() => { onPick(d.id); setOpen(false); }}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onPick(d.id); setOpen(false); } }}>
              <span class="grow"><b>{d.name}</b><span class="mono">{d.model ?? 'Apple TV'} · {d.address}</span></span>
              <span class="state-chip">{stateWord(d)}</span>
            </li>
          ))}
          {devices.length ? null : <li class="options__foot" role="presentation">No Apple TVs yet. Add one in Settings.</li>}
        </ul>
      ) : null}
    </div>
  );
}

export interface AppListState {
  /** Null while it loads, or when it isn't paired or didn't load. */
  readonly apps: readonly AtvApp[] | null;
  readonly problem: string | null;
  readonly refreshing: boolean;
  readonly refresh: () => void;
}

/** The picked Apple TV's installed apps (GET …/apps), and Refresh list (POST …/apps/refresh).
 * A load that fails while the Apple TV is still connecting (just after pairing, or waking) tries
 * again once it connects; the director serves its cached list when it has one. */
export function useAppList(api: Api, deviceId: string, paired: boolean, connected: boolean): AppListState {
  const [loaded, setLoaded] = useState<{ readonly id: string; readonly apps: readonly AtvApp[] } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const have = loaded?.id === deviceId;
  useEffect(() => {
    setProblem(null);
    if (!deviceId || !paired || have) return undefined;
    let live = true;
    api.appleTvApps(deviceId).then(
      (apps) => live && setLoaded({ id: deviceId, apps }),
      () => live && setProblem(connected ? 'The app list didn’t load. The Apple TV may be asleep.'
        : 'The app list loads once the Apple TV connects.'),
    );
    return () => {
      live = false;
    };
  }, [api, deviceId, paired, connected, have]);
  const refresh = () => {
    setRefreshing(true);
    api.refreshAppleTvApps(deviceId).then(
      (apps) => { setLoaded({ id: deviceId, apps }); setProblem(null); },
      () => setProblem('The app list didn’t refresh. The Apple TV may be asleep.'),
    ).finally(() => setRefreshing(false));
  };
  return { apps: have && loaded ? loaded.apps : null, problem, refreshing, refresh };
}

interface AppMultiSelectProps {
  readonly trigger: NowPlayingTrigger;
  readonly device: AppleTv | null;
  readonly list: AppListState;
  readonly onChange: (t: NowPlayingTrigger) => void;
}

function Chip({ chip, onRemove }: { readonly chip: AppChip; readonly onRemove: () => void }) {
  return (
    <span class="chip" style={chip.missing ? { color: 'var(--text-3)' } : undefined} title={chip.missing ? 'Not on this Apple TV now' : chip.bundle_id}>
      <Mono name={chip.name} />{chip.name}
      <button type="button" aria-label={`Remove ${chip.name}`} onClick={onRemove}>{Icon.x()}</button>
    </span>
  );
}

function AppMultiSelect({ trigger, device, list, onChange }: AppMultiSelectProps) {
  const uid = useId();
  const [q, setQ] = useState('');
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const paired = device?.paired.companion ?? false;
  const recent = device?.recent_apps ?? [];
  const chips = appChips(trigger.apps, list.apps, recent);
  const sections = appOptions(list.apps, recent, q);
  const atCap = trigger.apps.length >= MAX_TRIGGER_APPS;
  const unseen = paired ? chips.filter((c) => c.unseen && !c.missing) : [];
  useEffect(() => {
    if (!open) return undefined;
    const outside = (e: PointerEvent) => {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);
  const toggle = (id: string) => onChange(toggleApp(trigger, id));
  const option = (a: AtvApp) => {
    const selected = trigger.apps.includes(a.bundle_id);
    const choose = () => (selected || !atCap) && toggle(a.bundle_id);
    return (
      <li key={a.bundle_id} role="option" aria-selected={selected} aria-disabled={!selected && atCap ? 'true' : undefined} tabIndex={0}
        onPointerDown={(e) => e.preventDefault()} onClick={choose}
        onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); choose(); } }}>
        <span class="check">{Icon.check()}</span><Mono name={a.name} lg />
        <span class="grow"><b>{a.name}</b><span class="mono">{a.bundle_id}</span></span>
      </li>
    );
  };
  const total = list.apps?.length ?? 0;
  const foot = atCap ? `You’ve chosen ${MAX_TRIGGER_APPS} apps, the most a rule can have.`
    : list.apps ? `${trigger.apps.length} of ${total} apps on ${device?.name ?? 'this Apple TV'}`
      : list.problem ?? 'Loading the app list…';
  const h = appsHint(paired, trigger.apps.length);
  const hint = h.count === null ? h.text : <><b>{h.count}</b> {h.text}</>;
  // Without the app list, chosen apps still filter and can be removed; only adding needs the list.
  const inert = !paired && chips.length === 0;
  return (
    <li class="stack">
      <span class="label-line"><span class="k" id={`${uid}-label`}>Apps</span><span class="apps-hint">{hint}</span></span>
      <div class="combo" ref={wrap} onKeyDown={(e) => e.key === 'Escape' && setOpen(false)}>
        <div class={`chips-box${inert ? ' is-disabled' : ''}`} aria-disabled={inert ? 'true' : undefined}>
          {chips.length ? chips.map((c) => <Chip key={c.bundle_id} chip={c} onRemove={() => toggle(c.bundle_id)} />)
            : <span class="any">Any app</span>}
          <input type="search" role="combobox" aria-expanded={open} aria-controls={`${uid}-list`} aria-labelledby={`${uid}-label`}
            placeholder={chips.length ? 'Add an app' : 'Type to pick apps'} autocomplete="off" value={q} disabled={!paired}
            onFocus={() => setOpen(true)} onInput={(e) => { setQ(e.currentTarget.value); setOpen(true); }} />
        </div>
        {open && paired ? (
          <ul class="options options--multi" id={`${uid}-list`} role="listbox" aria-multiselectable="true"
            aria-label={`Apps on ${device?.name ?? 'this Apple TV'}`}>
            {sections.recent.length ? <li class="options__label" role="presentation">Recently playing</li> : null}
            {sections.recent.map(option)}
            {sections.recent.length && sections.installed.length ? <li class="options__label" role="presentation">Installed</li> : null}
            {sections.installed.map(option)}
            <li class="options__foot" role="presentation" aria-live="polite"><span>{foot}</span>
              <button class="link-btn" type="button" disabled={list.refreshing} onClick={list.refresh}>{list.refreshing ? 'Refreshing…' : 'Refresh list'}</button></li>
          </ul>
        ) : null}
      </div>
      {!paired && device ? (
        <p class="apps-off"><span>{appsOffText(trigger.apps.length)}</span>
          <a class="btn btn--small" href={hashFor({ page: 'apple-tv', mode: 'companion', id: device.id })}>{Icon.plus()}Pair app list</a></p>
      ) : null}
      {unseen.length ? (
        <p class="apps-hint">{unseen.map((c) => c.name).join(', ')} {unseen.length === 1 ? 'hasn’t' : 'haven’t'} been seen playing yet.
          Some apps report a different id while they play; if the card doesn’t start, pick the app from Recently playing.</p>
      ) : null}
    </li>
  );
}

export interface NowPlayingFieldsProps {
  readonly api: Api;
  readonly trigger: NowPlayingTrigger;
  /** The picked HA player's live state (null until saved, or for an Apple TV). */
  readonly haPlayer: HaPlayer | null;
  /** The picked HA player as the picker shows it, when known. */
  readonly haEntity: HaEntity | null;
  readonly onPickEntity: (e: HaEntity) => void;
  /** The picked Apple TV's app list, from useAppList (the editor also names apps from it). */
  readonly list: AppListState;
  /** Null while GET /api/apple-tvs loads. */
  readonly devices: readonly AppleTv[] | null;
  readonly errors: FieldErrors;
  readonly onChange: (t: NowPlayingTrigger) => void;
}

export function NowPlayingFields({ api, trigger, haPlayer, haEntity, onPickEntity, list, devices, errors, onChange }: NowPlayingFieldsProps) {
  const backend = backendOf(trigger);
  const held = (
    <HeldRows trigger={trigger} errors={errors} onChange={onChange}
      holdLabel="Keep showing after" holdHint="it pauses, stops or switches app" capHint="even if it’s still playing" />
  );
  const seg = <BackendSeg value={backend} onChange={(b) => onChange(switchBackend(trigger, b))} />;
  if (trigger.entity_id !== undefined) {
    return (
      <>
        {seg}
        <li class="stack">
          <span class="k" id="player-label">Media player</span>
          <HaPlayerPick api={api} entityId={trigger.entity_id} entity={haEntity} invalid={has(errors, 'trigger.entity_id')} labelledBy="player-label"
            onPick={(e) => { onPickEntity(e); onChange({ ...trigger, entity_id: e.entity_id }); }} />
        </li>
        <HaAppSelect trigger={trigger} player={haPlayer} onChange={onChange} />
        {held}
      </>
    );
  }
  const device = devices?.find((d) => d.id === trigger.device_id) ?? null;
  return (
    <>
      {seg}
      <li class="stack">
        <span class="k" id="dev-label">Apple TV</span>
        {devices ? (
          <DeviceCombo devices={devices} value={trigger.device_id} appCount={list.apps?.length ?? null}
            invalid={has(errors, 'trigger.device_id')} onPick={(id) => onChange({ ...trigger, device_id: id })} />
        ) : <span class="secondary">Loading…</span>}
      </li>
      <AppMultiSelect trigger={trigger} device={device} list={list} onChange={onChange} />
      {held}
    </>
  );
}
