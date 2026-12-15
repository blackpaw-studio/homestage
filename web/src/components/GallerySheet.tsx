// The setup gallery: a sheet of ready-made cards and rules. Each recipe is built by gallery.ts and saved through the
// same whole-settings PUT as the editors, so server validation and version conflicts behave the same way.
import { useEffect, useMemo, useState } from 'preact/hooks';
import type { Api, AppleTv, HaEntity, RulesSettingsResponse } from '../api';
import type { GalleryContext, GalleryInputs, Recipe, RecipeGroup } from '../gallery';
import { RECIPES } from '../gallery';
import { ConflictNotice, useEditorSave } from '../pages/common';
import { RecipeCard, type PlayerOption } from './RecipeCard';
import { Sheet } from './Sheet';
import { Notice } from './ui';

const GROUPS: readonly { readonly group: RecipeGroup; readonly label: string }[] = [
  { group: 'Cards', label: 'Cards and activities' },
  { group: 'Rules', label: 'When to play' },
];
const MEDIA_PLAYER_DOMAIN = 'media_player';

export interface GallerySheetProps {
  readonly open: boolean;
  readonly api: Api;
  readonly loaded: RulesSettingsResponse;
  readonly appleTvs: readonly AppleTv[];
  readonly onSaved: (next: RulesSettingsResponse) => void;
  /** A recipe was added: the page behind should show it. */
  readonly onAdded: () => void;
  readonly onClose: () => void;
  /** The page behind has unsaved edits; adding would reload it, so adding waits. */
  readonly unsaved: boolean;
}

/** Selectable Home Assistant media players, once connected. Empty while loading or when the lookup fails. */
function useHaPlayers(api: Api, connected: boolean): readonly HaEntity[] {
  const [players, setPlayers] = useState<readonly HaEntity[]>([]);
  useEffect(() => {
    if (!connected) return undefined;
    const abort = new AbortController();
    api.haEntities('', abort.signal, MEDIA_PLAYER_DOMAIN).then(
      (list) => { if (!abort.signal.aborted) setPlayers(list); },
      () => undefined,
    );
    return () => abort.abort();
  }, [api, connected]);
  return players;
}

export function GallerySheet({ open, ...rest }: GallerySheetProps) {
  return (
    <Sheet open={open} title="Add from gallery" onClose={rest.onClose} returnTo="[data-gallery-opener]">
      <GalleryBody {...rest} />
    </Sheet>
  );
}

function GalleryBody({ api, loaded, appleTvs, onSaved, onAdded, unsaved }: Omit<GallerySheetProps, 'open' | 'onClose'>) {
  const save = useEditorSave(api, loaded, onSaved);
  const [added, setAdded] = useState<ReadonlySet<string>>(new Set());
  const [pending, setPending] = useState<{ readonly recipe: Recipe; readonly inputs: GalleryInputs } | null>(null);
  const haConnected = loaded.info.ha === 'connected';
  const haPlayers = useHaPlayers(api, haConnected);

  const players = useMemo<readonly PlayerOption[]>(() => [
    ...appleTvs.map((d): PlayerOption => ({ key: { device_id: d.id }, label: d.name, group: 'Apple TV' })),
    ...haPlayers.map((e): PlayerOption => ({ key: { entity_id: e.entity_id }, label: e.name || e.entity_id, group: 'Home Assistant' })),
  ], [appleTvs, haPlayers]);
  const ctx: GalleryContext = { players: players.map((p) => p.key), haConnected };

  const run = async (recipe: Recipe, inputs: GalleryInputs): Promise<boolean> => {
    setPending({ recipe, inputs });
    const res = await save.save((base) => {
      const out = recipe.build(base, inputs);
      return 'settings' in out ? out.settings : base;
    });
    if (!res) return false;
    setPending(null);
    setAdded(new Set([...added, recipe.id]));
    onAdded();
    return true;
  };

  const problem = save.problem ?? (Object.keys(save.fields).length ? Object.values(save.fields).join(' ') : null);
  return (
    <>
      <p class="sheet__lede">Ready-made cards and rules. Each one is added with sensible defaults, and you can change it afterwards in its editor.</p>
      {unsaved ? (
        <Notice tone="info" title="Save or discard your edits first">
          Adding from the gallery reloads the page behind it, which would drop what you’ve changed here.
        </Notice>
      ) : null}
      {save.conflict && pending ? (
        <ConflictNotice busy={save.saving} onKeepMine={() => void run(pending.recipe, pending.inputs)} onDiscardMine={() => { save.dismiss(); setPending(null); }} />
      ) : null}
      {problem ? <Notice tone="error" title="That didn’t work">{problem}</Notice> : null}
      {GROUPS.map(({ group, label }) => (
        <section class="group" key={group} aria-labelledby={`gallery-${group}`}>
          <h3 class="group__label" id={`gallery-${group}`}>{label}</h3>
          <ul class="list surface recipes">
            {RECIPES.filter((r) => r.group === group).map((recipe) => (
              <RecipeCard key={recipe.id} api={api} recipe={recipe} settings={loaded.settings} ctx={ctx} players={players}
                justAdded={added.has(recipe.id)} locked={unsaved || save.saving} saving={save.saving && pending?.recipe.id === recipe.id}
                onAdd={run} />
            ))}
          </ul>
        </section>
      ))}
    </>
  );
}
