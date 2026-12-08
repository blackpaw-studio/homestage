// Settings › App icons: every app an Apple TV has reported, with the icon the Now Playing card
// shows for it and where that icon comes from. Upload, Replace and Remove act at once, outside the
// save bar. Styling, so a TDD exception; the words and checks come from appIconsModel.ts.
import { useEffect, useState } from 'preact/hooks';
import { ApiError, appIconUrl, type Api, type AppIcon } from '../api';
import { monogramGlyph, sourceLabel, tooLargeError } from '../appIconsModel';
import { Button, Icon } from './ui';

export interface AppIconsGroupProps {
  readonly api: Api;
}

interface RowProblem {
  readonly bundleId: string;
  readonly message: string;
}

const failed = (e: unknown, fallback: string): string => (e instanceof ApiError ? e.message : fallback);

interface RowProps {
  readonly app: AppIcon;
  readonly version: number;
  readonly busy: boolean;
  readonly problem: string | null;
  readonly onFile: (file: File) => void;
  readonly onRemove: () => void;
}

function Row({ app, version, busy, problem, onFile, onRemove }: RowProps) {
  const name = app.name ?? app.bundle_id;
  const verb = app.source === 'upload' ? 'Replace' : 'Upload';
  return (
    <li class={`atv-row app-icon-row${problem ? ' is-error' : ''}`}>
      {app.source
        ? <img class="tile app-icon" src={appIconUrl(app.bundle_id, version)} alt={`${name} icon`} width={44} height={44} />
        : <span class="tile app-icon app-icon--mono" aria-hidden="true">{monogramGlyph(app.name, app.bundle_id)}</span>}
      <span class="atv-row__body"><b>{name}</b><span class="mono">{app.bundle_id}</span></span>
      <span class="app-icon-row__source">{sourceLabel(app.source)}</span>
      <span class="atv-row__actions">
        <label class={`btn btn--small${busy ? ' is-busy' : ''}`}>
          {verb}
          <input class="visually-hidden" type="file" accept="image/png,image/jpeg" disabled={busy}
            aria-label={`${verb} the icon for ${name}`}
            onChange={(e) => {
              const file = e.currentTarget.files?.[0];
              e.currentTarget.value = ''; // the same file can be picked again after a refusal
              if (file) onFile(file);
            }} />
        </label>
        {app.source === 'upload'
          ? <Button small label="Remove" disabled={busy} onClick={onRemove} />
          : null}
      </span>
      {problem ? <div class="row-note row-note--danger" role="alert">{Icon.alert()}<div><strong>That didn’t work</strong>{problem}</div></div> : null}
    </li>
  );
}

export function AppIconsGroup({ api }: AppIconsGroupProps) {
  const [apps, setApps] = useState<readonly AppIcon[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<RowProblem | null>(null);
  const [versions, setVersions] = useState<Readonly<Record<string, number>>>({});

  useEffect(() => {
    let live = true;
    api.appIcons()
      .then((list) => { if (live) setApps(list); })
      .catch((e: unknown) => { if (live) setLoadError(failed(e, 'The app list couldn’t be loaded.')); });
    return () => { live = false; };
  }, [api]);

  const act = async (bundleId: string, run: () => Promise<{ readonly source: AppIcon['source'] }>) => {
    setBusy(bundleId);
    setProblem(null);
    try {
      const { source } = await run();
      setApps((list) => list?.map((a) => (a.bundle_id === bundleId ? { ...a, source } : a)) ?? list);
      setVersions((v) => ({ ...v, [bundleId]: (v[bundleId] ?? 0) + 1 }));
    } catch (e) {
      setProblem({ bundleId, message: failed(e, 'The icon couldn’t be saved. Try again in a moment.') });
    } finally {
      setBusy(null);
    }
  };

  const upload = (bundleId: string, file: File) => {
    const tooBig = tooLargeError(file.size);
    if (tooBig) {
      setProblem({ bundleId, message: tooBig });
      return;
    }
    void act(bundleId, () => api.uploadAppIcon(bundleId, file));
  };

  const body = () => {
    if (loadError) return <li><span class="k">{loadError}</span></li>;
    if (!apps) return <li><span class="k">Loading…</span></li>;
    if (!apps.length) {
      return (
        <li class="unset"><span class="tile">{Icon.photo()}</span>
          <b>No apps yet</b><span>Apps show here once an Apple TV reports playing them.</span></li>
      );
    }
    return apps.map((app) => (
      <Row key={app.bundle_id} app={app} version={versions[app.bundle_id] ?? 0} busy={busy === app.bundle_id}
        problem={problem?.bundleId === app.bundle_id ? problem.message : null}
        onFile={(file) => upload(app.bundle_id, file)}
        onRemove={() => void act(app.bundle_id, () => api.deleteAppIcon(app.bundle_id))} />
    ));
  };

  return (
    <section class="group" aria-labelledby="g-app-icons">
      <h2 class="group__label" id="g-app-icons">App icons</h2>
      <ul class="list surface">{body()}</ul>
      <p class="group__foot">
        The Now Playing card shows each app’s icon. It comes from the App Store when the app is listed there;
        upload a PNG or JPEG (up to 1 MB, 64 to 2048 pixels) to use your own. Non-square images are cropped to the centre.
      </p>
    </section>
  );
}
