// Settings v3"): the Rules switch, Retries and Map tiles, plus the
// read-only device list with a Home Assistant row. Sources, rules and crops live on their own pages.
import { useEffect, useState } from 'preact/hooks';
import type { HaLink, ReceiverInfo } from '../api';
import { countChanges } from '../changes';
import { storefrontError } from '../appIconsModel';
import { AppIconsGroup } from '../components/AppIconsGroup';
import { CalendarsGroup } from '../components/CalendarsGroup';
import { sourcesDraft, toSourcesPayload, validateSources, type SourceDraft } from '../calendarSourcesForm';
import { calendarsDraft, toCalendarsPayload, validateCalendars } from '../calendarsForm';
import { LocationGroup } from '../components/LocationGroup';
import { MapTilesGroup } from '../components/MapTilesGroup';
import { WeatherGroup } from '../components/WeatherGroup';
import { isWholeIn } from '../formRules';
import { fmtTime, fmtVersion } from '../format';
import { AppleTvsGroup } from '../components/AppleTvsGroup';
import { ReceiverGroup } from '../components/ReceiverGroup';
import type { AppleTvsState } from '../hooks';
import { locationDraft, toLocationPayload, validateLocation, type LocationDraft } from '../locationForm';
import { DEFAULT_ROTATE_S, intervalOptions, validateInterval } from '../rotationForm';
import { tilesDraft, toTilesPayload, validateTiles, type TilesDraft } from '../tilesForm';
import { toWeatherPayload, validateWeather, weatherDraft, type WeatherDraft } from '../weatherForm';
import { ConflictNotice, ErrorSummary, GroupFoot, SaveBar, useEditorSave, type EditorProps } from './common';

export const MAX_RETRIES = 10;

interface Draft {
  readonly enabled: boolean;
  readonly retry_count: number;
  readonly tiles: TilesDraft;
  readonly icon_storefront: string;
  readonly rotate_interval_s: number;
  readonly location: LocationDraft;
  readonly weather: WeatherDraft;
  readonly calendars: readonly string[];
  readonly sources: readonly SourceDraft[];
}

const retryError = (n: number): string | null => (isWholeIn(n, 0, MAX_RETRIES) ? null : `Retries must be 0 to ${MAX_RETRIES}.`);

function HaValue({ link, host }: { readonly link: HaLink; readonly host: string | null }) {
  if (link === 'unconfigured') return <span style={{ color: 'var(--text-3)' }}>Not configured</span>;
  const state = link === 'connected' ? <><span class="dot" />Connected</> : <span class="v--error"><span class="dot" />Disconnected</span>;
  return <>{host ? <span class="v__line mono">{host}</span> : null}<span class="v__line">{state}</span></>;
}

export interface SettingsPageProps extends EditorProps {
  readonly receiver: ReceiverInfo | null;
  readonly appleTvs: AppleTvsState;
}

export function SettingsPage({ api, status, loaded, onSaved, onDirtyChange, receiver, appleTvs }: SettingsPageProps) {
  const pick = (r: typeof loaded): Draft => ({
    enabled: r.settings.enabled, retry_count: r.settings.retry_count, tiles: tilesDraft(r.settings.map_tiles),
    icon_storefront: r.settings.icon_storefront, rotate_interval_s: r.settings.rotate_interval_s ?? DEFAULT_ROTATE_S,
    location: locationDraft(r.info), weather: weatherDraft(r.settings.weather), calendars: calendarsDraft(r.settings),
    sources: sourcesDraft(r.settings),
  });
  const [original, setOriginal] = useState<Draft>(() => pick(loaded));
  const [draft, setDraft] = useState<Draft>(original);
  const [tried, setTried] = useState(false);
  const [savedAt, setSavedAt] = useState<string | null>(null);
  const [iconsKey, setIconsKey] = useState(0);
  const [calendarsKey, setCalendarsKey] = useState(0); // restarts the calendar forms after a save or discard
  const [keyCheck, setKeyCheck] = useState<'ok' | 'unverified' | undefined>(undefined);
  const save = useEditorSave(api, loaded, onSaved);
  const changes = countChanges(original, draft);
  const tz = loaded.info.location.tz;
  const info = loaded.info;

  useEffect(() => onDirtyChange(changes > 0), [changes, onDirtyChange]);
  useEffect(() => () => onDirtyChange(false), [onDirtyChange]);

  const clientError = retryError(draft.retry_count);
  const storefrontClient = storefrontError(draft.icon_storefront);
  const storefront = (tried ? storefrontClient : null) ?? save.fields.icon_storefront ?? null;
  const intervalClient = validateInterval(draft.rotate_interval_s);
  const interval = (tried ? intervalClient : null) ?? save.fields.rotate_interval_s ?? null;
  const tileErrors = validateTiles(draft.tiles);
  const locationClient = validateLocation(draft.location);
  const locationShown = { ...save.fields, ...(tried ? locationClient : {}) };
  const locationCount = Object.keys(locationShown).filter((k) => k.startsWith('location.')).length;
  const weatherClient = validateWeather(draft.weather);
  const weatherShown = { ...save.fields, ...(tried ? weatherClient : {}) };
  const weatherCount = Object.keys(weatherShown).filter((k) => k.startsWith('weather.')).length;
  const calendarsClient = {
    ...validateCalendars(draft.calendars), ...validateSources(draft.sources, original.sources, draft.calendars.length),
  };
  const calendarsShown = { ...save.fields, ...(tried ? calendarsClient : {}) };
  const calendarCount = Object.keys(calendarsShown).filter((k) => /^calendar(s|_sources)($|\.)/.test(k)).length;
  const retries = (tried ? clientError : null) ?? save.fields.retry_count ?? null;
  const tilesShown = { ...save.fields, ...(tried ? tileErrors : {}) };
  const tileCount = Object.keys(tilesShown).filter((k) => k.startsWith('map_tiles.')).length;
  const errorCount = (retries ? 1 : 0) + (save.fields.enabled ? 1 : 0) + tileCount + (storefront ? 1 : 0) + (interval ? 1 : 0) + locationCount + weatherCount + calendarCount;

  const submit = async (e?: Event) => {
    e?.preventDefault();
    setTried(true);
    if (clientError || storefrontClient || intervalClient || Object.keys(tileErrors).length || Object.keys(locationClient).length || Object.keys(weatherClient).length || Object.keys(calendarsClient).length) return;
    const location = toLocationPayload(draft.location, original.location); // undefined: the saved one stays
    const weather = toWeatherPayload(draft.weather, original.weather); // undefined: the saved one stays
    const sources = toSourcesPayload(draft.sources, original.sources); // undefined: the saved ones stay
    const res = await save.save((base) => ({
      ...base, enabled: draft.enabled, retry_count: draft.retry_count, map_tiles: toTilesPayload(draft.tiles),
      icon_storefront: draft.icon_storefront, rotate_interval_s: draft.rotate_interval_s, calendars: toCalendarsPayload(draft.calendars),
      ...(location === undefined ? {} : { location }),
      ...(weather === undefined ? {} : { weather }),
      ...(sources === undefined ? {} : { calendar_sources: sources }),
    }));
    if (!res) return;
    setKeyCheck(res.weather_key_check);
    if (res.settings.icon_storefront !== original.icon_storefront) setIconsKey((k) => k + 1); // sources may change
    setOriginal(pick(res));
    setDraft(pick(res));
    setCalendarsKey((k) => k + 1);
    setTried(false);
    setSavedAt(fmtTime(new Date().toISOString(), tz));
  };
  const discardMine = () => {
    if (save.conflict) {
      setOriginal(pick(save.conflict));
      setDraft(pick(save.conflict));
      setCalendarsKey((k) => k + 1);
    }
    save.dismiss();
  };

  return (
    <>
      <div class="page-head">
        <h1>Settings</h1>
        <p>Changes don’t need a director restart. A show that’s already playing may not pick them all up until it next starts.</p>
      </div>
      <div class="settings">
        <div class="settings__form">
        <ReceiverGroup receiver={receiver} />
        <AppleTvsGroup api={api} list={appleTvs.list} reload={appleTvs.reload} />
        <AppIconsGroup api={api} refreshKey={iconsKey} />
        <form class="settings__form" novalidate onSubmit={submit}>
          {save.conflict ? <ConflictNotice busy={save.saving} onKeepMine={() => void submit()} onDiscardMine={discardMine} /> : null}
          {save.problem ? <div class="notice notice--error" role="alert"><div><strong>That didn’t work</strong>{save.problem}</div></div> : null}
          <ErrorSummary count={errorCount} />

          <section class="group" aria-labelledby="g-schedule">
            <h2 class="group__label" id="g-schedule">Schedule</h2>
            <ul class="list surface">
              <li>
                <label class="k" for="enabled">Rules</label>
                <span class="switch">
                  <input type="checkbox" role="switch" id="enabled" checked={draft.enabled} onChange={(e) => setDraft({ ...draft, enabled: e.currentTarget.checked })} />
                  <span />
                </span>
              </li>
            </ul>
            <GroupFoot error={save.fields.enabled ?? null}>When off, no rules start. Play now still works.</GroupFoot>
          </section>

          <section class="group" aria-labelledby="g-retries">
            <h2 class="group__label" id="g-retries">Retries</h2>
            <ul class="list surface">
              <li>
                <label class="k" for="retries">Retries per show</label>
                <span>
                  <input id="retries" type="number" inputMode="numeric" min={0} max={MAX_RETRIES} aria-describedby="retries-msg"
                    value={Number.isFinite(draft.retry_count) ? draft.retry_count : ''} aria-invalid={retries ? 'true' : undefined}
                    onInput={(e) => {
                      const raw = e.currentTarget.value;
                      setDraft({ ...draft, retry_count: raw.trim() === '' ? Number.NaN : Number(raw) });
                    }} />
                </span>
              </li>
            </ul>
            <GroupFoot id="retries-msg" error={retries}>
              0 to {MAX_RETRIES}. Only for failures on our side, like a dropped source. A dismissal or takeover on the HomeView never retries.
            </GroupFoot>
          </section>

          <section class="group" aria-labelledby="g-rotation">
            <h2 class="group__label" id="g-rotation">Rotation</h2>
            <ul class="list surface">
              <li class={draft.rotate_interval_s !== original.rotate_interval_s ? 'is-changed' : undefined}>
                <label class="k" for="rotate-interval">Rotation interval</label>
                <span>
                  <select class="select" id="rotate-interval" aria-describedby="rotate-interval-msg" aria-invalid={interval ? 'true' : undefined}
                    value={String(draft.rotate_interval_s)}
                    onChange={(e) => setDraft({ ...draft, rotate_interval_s: Number(e.currentTarget.value) })}>
                    {intervalOptions(original.rotate_interval_s).map((o) => (
                      <option key={o.value} value={String(o.value)}>{o.label}</option>
                    ))}
                  </select>
                </span>
              </li>
            </ul>
            <GroupFoot id="rotate-interval-msg" error={interval}>
              How long each rotating rule holds the screen before the next one takes a turn.
            </GroupFoot>
          </section>

          <LocationGroup api={api} info={info} ha={status.ha} draft={draft.location} original={original.location}
            errors={locationShown} onChange={(location) => setDraft({ ...draft, location })} />

          <WeatherGroup draft={draft.weather} original={original.weather} errors={weatherShown} keyCheck={keyCheck}
            onChange={(weather) => setDraft({ ...draft, weather })} />

          <CalendarsGroup api={api} ha={status.ha} draft={draft.calendars} original={original.calendars}
            sources={draft.sources} originalSources={original.sources} resetKey={calendarsKey}
            errors={calendarsShown} loadErrors={status.calendar_errors}
            onChange={(calendars) => setDraft({ ...draft, calendars })} onSourcesChange={(sources) => setDraft({ ...draft, sources })} />

          <MapTilesGroup draft={draft.tiles} original={original.tiles} defaults={info.map_tiles_default} keyFromEnv={info.map_key_from_env}
            errors={tilesShown} onChange={(tiles) => setDraft({ ...draft, tiles })} />

          <section class="group" aria-labelledby="g-icon-lookup">
            <h2 class="group__label" id="g-icon-lookup">Icon lookup</h2>
            <ul class="list surface">
              <li class={draft.icon_storefront !== original.icon_storefront ? 'is-changed' : undefined}>
                <label class="k" for="storefront">App Store country</label>
                <span>
                  <input id="storefront" type="text" maxLength={2} spellcheck={false} autocomplete="off" aria-describedby="storefront-msg"
                    style={{ width: '4em' }} value={draft.icon_storefront} aria-invalid={storefront ? 'true' : undefined}
                    onInput={(e) => setDraft({ ...draft, icon_storefront: e.currentTarget.value.trim().toLowerCase() })} />
                </span>
              </li>
            </ul>
            <GroupFoot id="storefront-msg" error={storefront}>
              Two letters, like us or gb. App icons you haven’t uploaded are looked up in this App Store.
            </GroupFoot>
          </section>

          <SaveBar changes={changes} saving={save.saving} label="Save changes" savedAt={savedAt}
            onDiscard={() => {
              setDraft(original);
              setCalendarsKey((k) => k + 1);
              setTried(false);
            }} />
        </form>
        </div>

        <aside class="settings__aside" aria-labelledby="g-device">
          <h2 class="group__label" id="g-device">Device and service</h2>
          <ul class="list surface">
            <li><span class="k">Output</span><span class="v">{info.output_size ? `${info.output_size.w} × ${info.output_size.h}` : '—'}</span></li>
            <li><span class="k">Home Assistant</span><span class="v"><HaValue link={status.ha} host={info.ha_host} /></span></li>
            <li><span class="k">Version</span><span class="v mono">{fmtVersion(status.version)}</span></li>
          </ul>
          <p class="group__foot">These come from the config file. Change them there and restart the director. The location is set under Location.</p>
        </aside>
      </div>
    </>
  );
}
