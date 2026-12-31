// The setup gallery: a sheet that opens on a grid of topics; a tile slides to that topic's page, where one Add saves
// the card and its optional rule together. Saving is the same whole-settings PUT as the editors use, so server
// validation and version conflicts behave the same way.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'preact/hooks';
import type { Api, AppleTv, HaEntity, RulesSettingsResponse } from '../api';
import { initialInputs, type GalleryContext, type GalleryInputs } from '../gallery';
import { TOPICS, topicAdded, topicApply, type Topic } from '../galleryTopics';
import { ConflictNotice, useEditorSave } from '../pages/common';
import { Sheet } from './Sheet';
import { TopicPage, type PlayerOption } from './TopicPage';
import { Icon, Notice } from './ui';

type IconName = keyof typeof Icon;
const TOPIC_ICON: Readonly<Record<string, IconName>> = {
  'my-team': 'ball', rain: 'cloudRain', alerts: 'alert', 'now-playing': 'nowPlaying', 'golden-hour': 'sun', mornings: 'calendar',
  doorbell: 'doorbell', 'someone-at-camera': 'video', 'morning-briefing': 'sun', agenda: 'calendar', 'next-up': 'calendar',
};
const MEDIA_PLAYER_DOMAIN = 'media_player';
const GRID_TITLE = 'Add from gallery';

export interface GallerySheetProps {
  readonly open: boolean;
  readonly api: Api;
  readonly loaded: RulesSettingsResponse;
  readonly appleTvs: readonly AppleTv[];
  readonly onSaved: (next: RulesSettingsResponse) => void;
  /** Something was added: the page behind should show it. */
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
  // The sheet's header follows the page, so the body owns the view and hands its title and back arrow up.
  const [header, setHeader] = useState<{ readonly title: string; readonly onBack: (() => void) | undefined }>({ title: GRID_TITLE, onBack: undefined });
  return (
    <Sheet open={open} title={header.title} onBack={header.onBack} onClose={rest.onClose} returnTo="[data-gallery-opener]">
      <GalleryBody {...rest} setHeader={setHeader} />
    </Sheet>
  );
}

/** What the page planned when Add was tapped: a conflict retry saves these parts, not a fresh plan. */
interface Attempt { readonly topic: Topic; readonly partIds: readonly string[]; readonly inputs: GalleryInputs }

function GalleryBody({ api, loaded, appleTvs, onSaved, onAdded, unsaved, setHeader }: Omit<GallerySheetProps, 'open' | 'onClose'> & {
  readonly setHeader: (h: { readonly title: string; readonly onBack: (() => void) | undefined }) => void;
}) {
  const save = useEditorSave(api, loaded, onSaved);
  const [view, setView] = useState<string | null>(null);
  const [pending, setPending] = useState<Attempt | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const tiles = useRef<Record<string, HTMLButtonElement | null>>({});
  const came = useRef<string | null>(null);
  const haConnected = loaded.info.ha === 'connected';
  const haPlayers = useHaPlayers(api, haConnected);

  const players = useMemo<readonly PlayerOption[]>(() => [
    ...appleTvs.map((d): PlayerOption => ({ key: { device_id: d.id }, label: d.name, group: 'Apple TV' })),
    ...haPlayers.map((e): PlayerOption => ({ key: { entity_id: e.entity_id }, label: e.name || e.entity_id, group: 'Home Assistant' })),
  ], [appleTvs, haPlayers]);
  const ctx: GalleryContext = { players: players.map((p) => p.key), haConnected };
  const topic = TOPICS.find((t) => t.id === view) ?? null;

  const show = (id: string | null) => {
    if (id !== null) came.current = id;
    save.dismiss();
    setPending(null);
    setNote(null);
    setView(id);
  };

  // Back on the grid: focus goes to the tile you came from.
  useEffect(() => {
    if (view === null && came.current !== null) tiles.current[came.current]?.focus();
  }, [view]);

  useLayoutEffect(() => {
    setHeader(topic ? { title: topic.title, onBack: () => show(null) } : { title: GRID_TITLE, onBack: undefined });
    // `show` closes over nothing that changes between views.
  }, [view]);

  const run = async (attempt: Attempt): Promise<boolean> => {
    setPending(attempt);
    // Rebuilt against the latest settings, so a conflict rebase that finds the topic blocked stops and says why.
    const res = await save.save(topicApply(attempt.topic, attempt.partIds, attempt.inputs, ctx));
    if (!res) return false;
    setPending(null);
    onAdded();
    setNote(`Added ${attempt.topic.title}.`);
    setView(null);
    return true;
  };

  const problem = save.problem ?? (Object.keys(save.fields).length ? Object.values(save.fields).join(' ') : null);
  const notices = (
    <>
      {unsaved ? (
        <Notice tone="info" title="Save or discard your edits first">
          Adding from the gallery reloads the page behind it, which would drop what you’ve changed here.
        </Notice>
      ) : null}
      {save.conflict && pending ? (
        <ConflictNotice busy={save.saving} onKeepMine={() => void run(pending)} onDiscardMine={() => { save.dismiss(); setPending(null); }} />
      ) : null}
      {problem ? <Notice tone="error" title="That didn’t work">{problem}</Notice> : null}
    </>
  );

  if (topic) {
    return (
      <div class="gallery-page" key={topic.id}>
        {notices}
        <TopicPage api={api} topic={topic} settings={loaded.settings} ctx={ctx} players={players} locked={unsaved || save.saving} saving={save.saving}
          onAdd={(t, partIds, inputs) => run({ topic: t, partIds, inputs })} />
      </div>
    );
  }

  const inputs = initialInputs(loaded.settings, ctx.players);
  return (
    <div class="gallery-grid" key="grid">
      {note ? <p class="sheet__lede" role="status">{note}</p> : null}
      {notices}
      <ul class="topics">
        {TOPICS.map((t) => {
          const done = topicAdded(loaded.settings, t, inputs, ctx);
          return (
            <li key={t.id}>
              <button class="topic-tile" type="button" ref={(el) => { tiles.current[t.id] = el; }} onClick={() => show(t.id)}>
                <span class="tile">{Icon[TOPIC_ICON[t.id] ?? 'card']()}</span>
                <span class="topic-tile__title">{t.title}</span>
                {done ? <span class="topic-tile__check" role="img" aria-label="Added">{Icon.check()}</span> : null}
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
