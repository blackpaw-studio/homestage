// Settings › Location: the home the weather, the sun and every clock use. Search a place, take Home Assistant's
// home, or type the numbers. Styling, so a TDD exception; the checks and fills come from locationForm.ts.
import { useEffect, useState } from 'preact/hooks';
import { ApiError, type Api, type GeocodePlace, type HaHome, type HaLink, type RulesInfo } from '../api';
import type { FieldErrors } from '../formRules';
import {
  MAX_QUERY_LENGTH, applyHaHome, editLocation, endSentence, formatCoord, locationChanged, locationSourceLabel, pickPlace, resetLocation,
  type LocationDraft,
} from '../locationForm';
import { GroupFoot } from '../pages/common';
import { Icon } from './ui';

export interface LocationGroupProps {
  readonly api: Api;
  readonly info: RulesInfo;
  readonly ha: HaLink;
  readonly draft: LocationDraft;
  readonly original: LocationDraft;
  readonly errors: FieldErrors;
  readonly onChange: (draft: LocationDraft) => void;
}

type Search = { readonly kind: 'idle' } | { readonly kind: 'busy' } | { readonly kind: 'done'; readonly places: readonly GeocodePlace[] }
  | { readonly kind: 'failed'; readonly message: string };

const placeLabel = (p: GeocodePlace): string => [p.name, p.admin, p.country].filter(Boolean).join(', ');

/** The browser's zone list, with the draft's own zone kept in it; null where the browser can't list them. */
function zoneOptions(current: string): readonly string[] | null {
  const lister = (Intl as unknown as { supportedValuesOf?: (key: string) => string[] }).supportedValuesOf;
  if (typeof lister !== 'function') return null;
  const zones = lister('timeZone');
  return current && !zones.includes(current) ? [current, ...zones] : zones;
}

export function LocationGroup({ api, info, ha, draft, original, errors, onChange }: LocationGroupProps) {
  const [query, setQuery] = useState('');
  const [search, setSearch] = useState<Search>({ kind: 'idle' });
  const [home, setHome] = useState<HaHome | null>(null);
  const [manualOpen, setManualOpen] = useState(false);
  const changed = locationChanged(draft, original);
  const canReset = !draft.reset && (info.location_source === 'settings' || changed);
  const zones = zoneOptions(draft.tz);
  const latError = errors['location.lat'] ?? null;
  const lonError = errors['location.lon'] ?? null;
  const tzError = errors['location.tz'] ?? null;
  const showManual = manualOpen || search.kind === 'failed' || draft.zoneNeeded || Boolean(latError || lonError || tzError);
  const def = info.location_default;

  useEffect(() => {
    if (ha !== 'connected') {
      setHome(null);
      return undefined;
    }
    let live = true;
    api.haHome().then((h) => { if (live) setHome(h); }, () => { if (live) setHome(null); });
    return () => { live = false; };
  }, [api, ha]);

  const runSearch = async (e: Event) => {
    e.preventDefault();
    const q = query.trim();
    if (!q) return;
    setSearch({ kind: 'busy' });
    try {
      setSearch({ kind: 'done', places: await api.geocode(q) });
    } catch (err) {
      setSearch({ kind: 'failed', message: err instanceof ApiError ? err.message : 'The place search isn’t available.' });
    }
  };

  const status = changed
    ? 'Unsaved'
    : `${locationSourceLabel(info.location_source)}${info.location_source === 'settings' ? ` · the config has ${formatCoord(def.lat)}, ${formatCoord(def.lon)}` : ''}`;

  return (
    <section class="group" aria-labelledby="g-location">
      <h2 class="group__label" id="g-location">Location</h2>
      <ul class="list surface">
        <li class={changed ? 'is-changed' : undefined}>
          <span class="k">Home</span>
          <span class="v">
            <span class="v__line mono">{draft.reset ? `${formatCoord(def.lat)}, ${formatCoord(def.lon)}` : `${formatCoord(draft.lat)}, ${formatCoord(draft.lon)}`}</span>
            <span class="v__line">{draft.reset ? def.tz : draft.tz || '—'}</span>
            <span class="v__line" style={{ color: 'var(--text-3)' }}>{draft.reset ? 'Back to the config on save' : status}</span>
          </span>
        </li>
        <li class="stack">
          <label class="k" for="place-search">Search for a place</label>
          <form class="label-line" novalidate onSubmit={runSearch}>
            <input class="wide" id="place-search" type="search" maxLength={MAX_QUERY_LENGTH} spellcheck={false} autocomplete="off"
              placeholder="A town, city or address" value={query} onInput={(e) => setQuery(e.currentTarget.value)}
              style={{ fontFamily: 'var(--font)', fontSize: 'var(--t-subhead)' }} />
            <button class="btn btn--small" type="submit" disabled={search.kind === 'busy' || !query.trim()}>{Icon.search()}Search</button>
          </form>
          {search.kind === 'busy' ? <p class="group__foot" role="status">Searching…</p> : null}
          {search.kind === 'failed' ? <p class="group__foot v--error" role="alert">{endSentence(search.message)} Enter the numbers below instead.</p> : null}
          {search.kind === 'done' && search.places.length === 0
            ? <p class="group__foot" role="status">No places found. Try another spelling, or enter the numbers below.</p> : null}
          {search.kind === 'done' && search.places.length > 0 ? (
            <ul class="list" aria-label="Places found">
              {search.places.map((p) => (
                <li key={`${p.lat},${p.lon},${p.name}`}>
                  <span class="k">{placeLabel(p)}<span style={{ color: 'var(--text-3)' }}> · {p.tz}</span></span>
                  <button class="btn btn--small" type="button" onClick={() => { onChange(pickPlace(draft, p)); setSearch({ kind: 'idle' }); }}>Use</button>
                </li>
              ))}
            </ul>
          ) : null}
        </li>
        {home ? (
          <li>
            <span class="k">Home Assistant’s home <span style={{ color: 'var(--text-3)' }}>{formatCoord(home.lat)}, {formatCoord(home.lon)}</span></span>
            <button class="btn btn--small" type="button" onClick={() => { onChange(applyHaHome(draft, home)); setManualOpen(home.tz === null); }}>
              Use Home Assistant’s home
            </button>
          </li>
        ) : null}
        <li>
          <span class="k">Saved override</span>
          <button class="btn btn--small" type="button" disabled={!canReset} onClick={() => onChange(resetLocation(info))}>{Icon.refresh()}Reset to config</button>
        </li>
      </ul>
      <details class="more" open={showManual} onToggle={(e) => setManualOpen(e.currentTarget.open)}>
        <summary>{Icon.chevron()}Enter coordinates</summary>
        <ul class="list">
          <li>
            <label class="k" for="loc-lat">Latitude</label>
            <input class="text" id="loc-lat" type="text" inputMode="decimal" spellcheck={false} autocomplete="off" aria-describedby="loc-msg"
              value={draft.lat} aria-invalid={latError ? 'true' : undefined} onInput={(e) => onChange(editLocation(draft, { lat: e.currentTarget.value }))} />
          </li>
          <li>
            <label class="k" for="loc-lon">Longitude</label>
            <input class="text" id="loc-lon" type="text" inputMode="decimal" spellcheck={false} autocomplete="off" aria-describedby="loc-msg"
              value={draft.lon} aria-invalid={lonError ? 'true' : undefined} onInput={(e) => onChange(editLocation(draft, { lon: e.currentTarget.value }))} />
          </li>
          <li>
            <label class="k" for="loc-tz">Time zone</label>
            {zones ? (
              <select class="select loc-field" id="loc-tz" aria-describedby="loc-msg" aria-invalid={tzError ? 'true' : undefined}
                value={draft.tz} onChange={(e) => onChange(editLocation(draft, { tz: e.currentTarget.value }))}>
                {draft.tz === '' ? <option value="">Choose a time zone</option> : null}
                {zones.map((z) => <option key={z} value={z}>{z}</option>)}
              </select>
            ) : (
              <input id="loc-tz" type="text" spellcheck={false} autocomplete="off" placeholder="America/Denver" aria-describedby="loc-msg"
                value={draft.tz} aria-invalid={tzError ? 'true' : undefined} onInput={(e) => onChange(editLocation(draft, { tz: e.currentTarget.value }))} />
            )}
          </li>
        </ul>
      </details>
      <GroupFoot id="loc-msg" error={latError ?? lonError ?? tzError}>
        Weather alerts, sunrise and sunset, and every clock follow this. It applies as soon as you save.
        Alerts for the old place clear right away; feeds already playing show the new time zone from their next restart.
      </GroupFoot>
    </section>
  );
}
