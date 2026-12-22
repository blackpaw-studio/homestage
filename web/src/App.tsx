import { Fragment } from 'preact';
import { useCallback, useEffect, useMemo, useRef, useState } from 'preact/hooks';
import { createApi, UNREACHABLE } from './api';
import { fmtTime } from './format';
import { GallerySheet } from './components/GallerySheet';
import { SetupBanner } from './components/ReceiverGroup';
import { TopBar, sectionOf } from './components/TopBar';
import { Button, Notice } from './components/ui';
import { useFrames } from './frames';
import { useAppleTvs, useEntities, useNow, useReceiver, useRulesSettings, useStatus } from './hooks';
import { navigationDecision, parseHash, setupRedirect, type AppLocation } from './navigation';
import { AddAppleTv } from './pages/AddAppleTv';
import { Dashboard } from './pages/Dashboard';
import { RuleEditor } from './pages/RuleEditor';
import { ActivitiesPage } from './pages/Activities';
import { RulesPage } from './pages/RulesPage';
import { SettingsPage } from './pages/SettingsPage';
import { SetupWizard } from './pages/SetupWizard';
import { SourceEditor } from './pages/SourceEditor';
import { SourcesPage } from './pages/SourcesPage';
import { DEFAULT_CLIENT_NAME } from './setupModel';

const api = createApi();

const currentHash = () => location.hash || '#/';

export function App() {
  const now = useNow();
  const { status, error: statusError, staleSince, refresh } = useStatus(api);
  const store = useRulesSettings(api);
  const frames = useFrames(api);
  const info = store.data?.info;
  const entityIds = useMemo(
    () => [
      ...(store.data?.settings.rules ?? []).flatMap((r) => (r.trigger.type === 'ha_state' || r.trigger.type === 'ha_event' || r.trigger.type === 'now_playing'
        ? (r.trigger.entity_id !== undefined ? [r.trigger.entity_id] : []) : [])),
      // HA media players named by Now Playing sources and rules, so the dashboard and lists show their names.
      ...(store.data?.settings.sources ?? []).flatMap((s) => (s.kind === 'now_playing' && s.now_playing.entity_id !== undefined
        ? [s.now_playing.entity_id] : [])),
      // The entities activities read and are conditioned on.
      ...(store.data?.settings.activities ?? []).flatMap((a) => [a.entity, ...(a.active_when ? [a.active_when.entity_id] : [])]),
    ],
    [store.data],
  );
  const entities = useEntities(api, entityIds, info?.ha);
  // Until /api/receiver answers, treat the receiver as managed so a halted managed deploy never flashes Re-pair.
  const { receiver, reload: reloadReceiver } = useReceiver(api, status?.receiver);
  const appleTvs = useAppleTvs(api);
  const devices = appleTvs.list?.devices;

  // Every hash change (nav links, in-page links, browser Back) goes through one guard: while the
  // page has unsaved edits the change is undone and the user is asked first.
  const dirty = useRef(false);
  const committed = useRef(currentHash());
  const [loc, setLoc] = useState<AppLocation>(() => parseHash(committed.current));
  const [pending, setPending] = useState<string | null>(null);
  // The setup gallery sheet: opened by a button (remembering whether the page behind has unsaved edits) or by #/gallery.
  const [galleryOpen, setGalleryOpen] = useState(false);
  const [galleryUnsaved, setGalleryUnsaved] = useState(false);
  // Bumped after a gallery add so the page behind remounts and shows it.
  const [refreshKey, setRefreshKey] = useState(0);
  const openGallery = useCallback(() => {
    setGalleryUnsaved(dirty.current);
    setGalleryOpen(true);
  }, []);
  const closeGallery = useCallback(() => {
    setGalleryOpen(false);
    setGalleryUnsaved(false);
    if (parseHash(currentHash()).page === 'gallery') location.replace('#/');
  }, []);
  const onDirtyChange = useCallback((value: boolean) => {
    dirty.current = value;
  }, []);

  useEffect(() => {
    const onHashChange = () => {
      const target = currentHash();
      if (navigationDecision(dirty.current, committed.current, target) === 'block') {
        history.replaceState(null, '', committed.current);
        setPending(target);
        return;
      }
      committed.current = target;
      setPending(null);
      setLoc(parseHash(target));
      scrollTo(0, 0);
    };
    addEventListener('hashchange', onHashChange);
    return () => removeEventListener('hashchange', onHashChange);
  }, []);

  useEffect(() => {
    const guard = (e: BeforeUnloadEvent) => {
      if (!dirty.current) return;
      e.preventDefault();
      e.returnValue = '';
    };
    addEventListener('beforeunload', guard);
    return () => removeEventListener('beforeunload', guard);
  }, []);

  // First run: the dashboard opens the wizard once per page load while no receiver is set up.
  // "Set up later" goes to Settings, so the rest of the app stays reachable.
  const firstStatus = useRef(true);
  useEffect(() => {
    if (!status || !firstStatus.current) return;
    firstStatus.current = false;
    const target = setupRedirect(currentHash(), status.receiver);
    if (target) location.hash = target;
  }, [status]);

  /** Leave an editor after a save: it is clean, so the guard must not ask. */
  const go = useCallback((hash: string) => {
    dirty.current = false;
    location.hash = hash;
  }, []);

  const data = store.data;
  const page = () => {
    if (statusError && !status) return <Notice tone="error" title="Can’t reach the director">{statusError === UNREACHABLE ? 'Check that it’s running.' : statusError}</Notice>;
    if (!status || !data) return <p class="secondary" role="status">{store.error ?? 'Loading…'}</p>;
    const common = { api, status, frames, now };
    const editor = { ...common, loaded: data, onSaved: store.replace, onDirtyChange, go };
    switch (loc.page) {
      case 'rules': return <RulesPage {...common} openGallery={openGallery} loaded={data} entities={entities} onSaved={store.replace} reload={store.reload} />;
      case 'rule': return <RuleEditor key={loc.id} {...editor} id={loc.id} entities={entities} appleTvs={devices ?? null} />;
      case 'activities': return <ActivitiesPage {...editor} openGallery={openGallery} entities={entities} />;
      case 'sources': return <SourcesPage {...common} openGallery={openGallery} loaded={data} onSaved={store.replace} reload={store.reload} go={go} appleTvs={devices ?? []} entities={entities} />;
      case 'source': return <SourceEditor key={loc.id} {...editor} id={loc.id} appleTv={loc.appleTv ?? null} appleTvs={devices ?? null} />;
      case 'source-crop': return <SourceEditor key={loc.id} {...editor} id={loc.id} appleTv={null} appleTvs={devices ?? null} />;
      case 'settings': return <SettingsPage {...editor} receiver={receiver} appleTvs={appleTvs} />;
      default: return <Dashboard {...common} openGallery={openGallery} settings={data} entities={entities} refresh={refresh} receiverManaged={receiver?.managed_by_config ?? true} appleTvs={devices ?? []} />;
    }
  };

  const onReceiverChanged = useCallback(() => {
    void reloadReceiver();
    void refresh();
    void store.reload();
  }, [reloadReceiver, refresh, store.reload]);

  const unconfigured = status?.receiver === 'unconfigured';

  if (loc.page === 'apple-tv') {
    const saved = loc.mode === 'add' ? null : devices?.find((d) => d.id === loc.id) ?? null;
    if (!receiver || (loc.mode !== 'add' && !devices)) return <main class="wz"><p class="secondary" role="status">Loading…</p></main>;
    return (
      <AddAppleTv key={loc.mode === 'add' ? 'add' : `${loc.mode}/${loc.id}`} api={api} mode={loc.mode} saved={saved}
        clientName={receiver.client_name ?? DEFAULT_CLIENT_NAME} go={go} onChanged={appleTvs.reload} devices={devices ?? []} />
    );
  }

  if (loc.page === 'setup') {
    if (!receiver) return <main class="wz"><p class="secondary" role="status">Loading…</p></main>;
    return <SetupWizard key={loc.mode} api={api} mode={loc.mode} receiver={receiver} go={go} onChanged={onReceiverChanged} />;
  }

  return (
    <>
      <TopBar section={sectionOf(loc)} deviceName={unconfigured ? null : info?.device_name ?? 'HomeView'} deviceIp={info?.device_ip ?? null} />
      <main class="page" tabIndex={-1}>
        {unconfigured ? <SetupBanner /> : null}
        {pending ? (
          <Notice
            tone="info"
            title="Discard your unsaved changes?"
            actions={
              <>
                <Button small label="Keep editing" onClick={() => setPending(null)} />
                <Button small primary label="Discard" onClick={() => go(pending)} />
              </>
            }
          >
            You have edits that haven’t been saved.
          </Notice>
        ) : null}
        {staleSince !== null && data ? (
          <div style={{ marginBottom: 'var(--s-6)' }}>
            <Notice tone="error" title="Can’t reach the director">
              What you see is from {fmtTime(new Date(staleSince).toISOString(), data.info.location.tz)} and may be out of date.
            </Notice>
          </div>
        ) : null}
        <Fragment key={refreshKey}>{page()}</Fragment>
      </main>
      {data ? (
        <GallerySheet open={galleryOpen || loc.page === 'gallery'} api={api} loaded={data} appleTvs={devices ?? []}
          onSaved={store.replace} onAdded={() => setRefreshKey((k) => k + 1)} onClose={closeGallery} unsaved={galleryOpen && galleryUnsaved} />
      ) : null}
    </>
  );
}
