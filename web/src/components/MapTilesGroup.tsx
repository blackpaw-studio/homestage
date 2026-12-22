// Settings › Map tiles: the tile URL, its
// attribution, a write-only API key and Reset to default. The key is never shown: the field says
// whether one is saved, and typing replaces it.
import type { FieldErrors } from '../formRules';
import { GroupFoot } from '../pages/common';
import { isDefaultTiles, mapKeyMissing, type TilesDefault, type TilesDraft } from '../tilesForm';
import { Icon, Notice } from './ui';

export interface MapTilesGroupProps {
  readonly draft: TilesDraft;
  readonly original: TilesDraft;
  readonly defaults: TilesDefault;
  readonly keyFromEnv: boolean;
  readonly errors: FieldErrors;
  readonly onChange: (draft: TilesDraft) => void;
}

const Tok = ({ t }: { readonly t: string }) => <span class="tokens">{t}</span>;

function keyPlaceholder(d: TilesDraft, keyFromEnv: boolean): string {
  if (d.key.kind === 'clear') return 'Removed on save';
  if (d.keySet) return 'Saved · type to replace';
  return keyFromEnv ? 'Set by the config file · type to override' : 'Paste your key';
}

export function MapTilesGroup({ draft, original, defaults, keyFromEnv, errors, onChange }: MapTilesGroupProps) {
  const isDefault = isDefaultTiles(draft, defaults);
  const missing = mapKeyMissing(draft, keyFromEnv);
  const changed = (k: 'url_template' | 'attribution') => (draft[k] !== original[k] ? 'stack is-changed' : 'stack');
  const urlError = errors['map_tiles.url_template'] ?? null;
  const attrError = errors['map_tiles.attribution'] ?? null;
  const keyError = errors['map_tiles.api_key'] ?? null;
  const typed = draft.key.kind === 'set' ? draft.key.value : '';
  return (
    <section class="group" aria-labelledby="g-tiles">
      <h2 class="group__label" id="g-tiles">Map tiles</h2>
      {missing ? (
        <div style={{ marginBottom: 'var(--s-3)' }}>
          <Notice tone="info" title="Add a map key to show maps">This tile URL needs a key. Until one is saved, info cards show without a map.</Notice>
        </div>
      ) : null}
      <ul class="list surface">
        <li class={changed('url_template')}>
          <label class="k" for="tile-url">Tile URL</label>
          <input class="wide" id="tile-url" type="url" inputmode="url" spellcheck={false} autocomplete="off" aria-describedby="tiles-msg"
            value={draft.url_template} aria-invalid={urlError ? true : undefined} onInput={(e) => onChange({ ...draft, url_template: e.currentTarget.value })} />
        </li>
        <li class={changed('attribution')}>
          <label class="k" for="tile-attr">Attribution</label>
          <input class="wide" id="tile-attr" type="text" spellcheck={false} autocomplete="off" style={{ fontFamily: 'var(--font)', fontSize: 'var(--t-subhead)' }}
            value={draft.attribution} aria-invalid={attrError ? true : undefined} onInput={(e) => onChange({ ...draft, attribution: e.currentTarget.value })} />
        </li>
        <li class={draft.key.kind === 'keep' ? 'stack' : 'stack is-changed'}>
          <span class="label-line">
            <label class="k" for="tile-key">API key</label>
            {draft.key.kind === 'clear'
              ? <button class="btn btn--small" type="button" onClick={() => onChange({ ...draft, key: { kind: 'keep' } })}>Keep saved key</button>
              : draft.keySet ? <button class="btn btn--small" type="button" onClick={() => onChange({ ...draft, key: { kind: 'clear' } })}>Remove key</button> : null}
          </span>
          <input class="wide" id="tile-key" type="password" spellcheck={false} autocomplete="off" aria-describedby="key-msg"
            placeholder={keyPlaceholder(draft, keyFromEnv)} value={typed} disabled={draft.key.kind === 'clear'} aria-invalid={keyError ? true : undefined}
            onInput={(e) => {
              const value = e.currentTarget.value;
              onChange({ ...draft, key: value ? { kind: 'set', value } : { kind: 'keep' } });
            }} />
        </li>
        <li>
          <span class="k">{isDefault ? 'Default: CARTO Dark Matter' : <span style={{ color: 'var(--text-2)' }}>Custom tiles</span>}</span>
          <button class="btn btn--small" type="button" disabled={isDefault}
            onClick={() => onChange({ ...draft, url_template: defaults.url_template, attribution: defaults.attribution })}>{Icon.refresh()}Reset to default</button>
        </li>
      </ul>
      <GroupFoot id="tiles-msg" error={urlError ?? attrError}>
        Use <Tok t="{z}" />, <Tok t="{x}" /> and <Tok t="{y}" />. <Tok t="{s}" /> picks a subdomain, a to d, and <Tok t="{key}" /> is replaced by the API key.
        Info cards draw the attribution on every map, so keep your provider’s wording.
      </GroupFoot>
      {keyError ? <GroupFoot id="key-msg" error={keyError} /> : <p class="visually-hidden" id="key-msg">The key is stored on the director and never shown again.</p>}
    </section>
  );
}
