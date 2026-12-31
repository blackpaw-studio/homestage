// Settings › Weather: the rain provider and a write-only Pirate Weather key. The key is never shown: the row says
// "Key set ••••abcd" with Replace and Remove, and the result of the test call a new key gets on save.
import type { WeatherProvider } from '../api';
import type { FieldErrors } from '../formRules';
import { GroupFoot } from '../pages/common';
import {
  KEY_FIELD, PROVIDER_LABELS, keepKey, keyStatus, removeKey, replaceKey, weatherCheckMessage, type WeatherDraft,
} from '../weatherForm';

export interface WeatherGroupProps {
  readonly draft: WeatherDraft;
  readonly original: WeatherDraft;
  readonly errors: FieldErrors;
  /** The test call's result from the last save, if it made one. */
  readonly keyCheck: 'ok' | 'unverified' | undefined;
  readonly onChange: (draft: WeatherDraft) => void;
}

const PROVIDERS = Object.keys(PROVIDER_LABELS) as WeatherProvider[];

export function OpenMeteoCredit() {
  return <>Rain data by <a href="https://open-meteo.com/" target="_blank" rel="noopener noreferrer">Open-Meteo.com</a> (CC BY 4.0).</>;
}

/** The morning briefing's forecast and air quality come from Open-Meteo too. */
export function WeatherDataCredit() {
  return <>Weather data by <a href="https://open-meteo.com/" target="_blank" rel="noopener noreferrer">Open-Meteo.com</a>.</>;
}

export function WeatherGroup({ draft, original, errors, keyCheck, onChange }: WeatherGroupProps) {
  const status = keyStatus(draft);
  const error = errors[KEY_FIELD] ?? null;
  const checked = weatherCheckMessage(keyCheck);
  const typed = draft.key.kind === 'set' ? draft.key.value : '';
  return (
    <section class="group" aria-labelledby="g-weather">
      <h2 class="group__label" id="g-weather">Weather</h2>
      <ul class="list surface">
        <li class={draft.provider !== original.provider ? 'is-changed' : undefined}>
          <label class="k" for="weather-provider">Rain source</label>
          <span>
            <select class="select" id="weather-provider" value={draft.provider}
              onChange={(e) => onChange({ ...draft, provider: e.currentTarget.value as WeatherProvider })}>
              {PROVIDERS.map((p) => <option key={p} value={p}>{PROVIDER_LABELS[p]}</option>)}
            </select>
          </span>
        </li>
        <li class={draft.key.kind === 'keep' ? 'stack' : 'stack is-changed'}>
          <span class="label-line">
            <label class="k" for="weather-key">Pirate Weather key</label>
            {draft.key.kind === 'clear'
              ? <button class="btn btn--small" type="button" onClick={() => onChange(keepKey(draft))}>Keep saved key</button>
              : draft.keySet ? <button class="btn btn--small" type="button" onClick={() => onChange(removeKey(draft))}>Remove key</button> : null}
          </span>
          <input class="wide" id="weather-key" type="password" spellcheck={false} autocomplete="off" aria-describedby="weather-key-msg"
            placeholder={draft.key.kind === 'clear' ? 'Removed on save' : draft.keySet ? 'Replace: paste a new key' : 'Optional: paste your key'}
            value={typed} disabled={draft.key.kind === 'clear'} aria-invalid={error ? true : undefined}
            onInput={(e) => onChange(replaceKey(draft, e.currentTarget.value))} />
          {status ? <span class="hint hint--flush" role="status">{status}</span> : null}
        </li>
      </ul>
      {error ? <GroupFoot id="weather-key-msg" error={error} /> : (
        <GroupFoot id="weather-key-msg">
          Open-Meteo needs no key and gives 15-minute steps. A Pirate Weather key adds minute-by-minute rain. The key is checked when you save
          and is stored on the director, never shown again. <OpenMeteoCredit />
        </GroupFoot>
      )}
      {checked ? <p class="group__foot" role="status">{checked}</p> : null}
    </section>
  );
}
