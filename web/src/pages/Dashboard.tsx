import { useEffect, useRef, useState } from 'preact/hooks';
import { snapshotUrl, type AppleTv, type HaEntity, type RulesSettingsResponse, type Source } from '../api';
import { NowLine } from '../components/AppleTv';
import { FrameFailed } from '../components/FrameFailed';
import { GalleryButton, RouteLine, Thumb, Tile } from '../components/v3';
import { Button, CropImage, Icon, Notice, Pill } from '../components/ui';
import { deriveDashboard, pausedLines, type DashboardView } from '../dashboardModel';
import { fullHeight } from '../crop/math';
import type { Frames } from '../frames';
import { STATUS_POLL_MS, useInstalledAppNames, useTeamNames } from '../hooks';
import { hashFor } from '../navigation';
import type { PageCommon } from './common';

export interface DashboardProps extends PageCommon {
  readonly settings: RulesSettingsResponse;
  readonly entities: Readonly<Record<string, HaEntity>>;
  readonly refresh: () => Promise<void>;
  /** The config file owns the receiver (a halt then needs a redeploy, not the wizard). */
  readonly receiverManaged: boolean;
  /** GET /api/apple-tvs, polled with the status. */
  readonly appleTvs: readonly AppleTv[];
  readonly openGallery: () => void;
}

type Action = 'play' | 'stop' | 'skip' | 'resume';

export function Dashboard({ api, status, frames, now, settings, entities, refresh, receiverManaged, appleTvs, openGallery }: DashboardProps) {
  const [busy, setBusy] = useState<Action | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const entityNames = Object.fromEntries(Object.values(entities).map((e) => [e.entity_id, e.name]));
  const installedApps = useInstalledAppNames(api, settings.settings.rules, appleTvs);
  const teamNames = useTeamNames(api, settings.settings.rules);
  const ctx = {
    tz: settings.info.location.tz, now, deviceName: settings.info.device_name ?? 'your HomeView', settings: settings.settings,
    entityNames, receiverManaged, appleTvs, installedApps, teamNames,
  };
  const view = deriveDashboard(status, ctx);
  const paused = pausedLines(status, ctx);

  const run = async (action: Action, call: () => Promise<void>) => {
    setBusy(action);
    setActionError(null);
    try {
      await call();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    }
    await refresh();
    setBusy(null);
  };

  return (
    <div class="dash">
      {paused.length > 0 ? (
        <div class="dash__paused">
          <Notice
            tone="info"
            title="Paused"
            actions={<Button label="Resume" icon="play" primary busy={busy === 'resume'} disabled={busy !== null} onClick={() => void run('resume', api.resume)} />}
          >
            {paused.map((line) => <div key={line}>{line}</div>)}
          </Notice>
        </div>
      ) : null}
      <Hero view={view} settings={settings} frames={frames} now={now} />
      <div class="dash__side">
        <StatusCard
          openGallery={openGallery}
          view={view}
          settings={settings}
          frames={frames}
          busy={busy}
          error={actionError}
          playingSourceId={status.current?.rule_id === 'manual' ? status.current.source_id : null}
          onPlay={(id) => void run('play', () => api.playNow(id))}
          onStop={() => void run('stop', api.stop)}
          onSkip={() => void run('skip', api.skipToday)}
        />
        <UpNext view={view} />
        <Details view={view} appleTvs={appleTvs} />
      </div>
    </div>
  );
}

interface HeroProps {
  readonly view: DashboardView;
  readonly settings: RulesSettingsResponse;
  readonly frames: Frames;
  readonly now: Date;
}

/** A Now Playing source shows its drawn frame as is, refreshed at the status cadence, with no
 * caption: the card already carries its title and progress. Dimmed like a stream when not showing. */
function DrawnHero({ view, source, now }: { readonly view: DashboardView; readonly source: Source; readonly now: Date }) {
  return (
    <section class={`hero hero--drawn${view.hero.live ? '' : ' is-off'}`} aria-labelledby="hero-title">
      <img class="hero__img" src={snapshotUrl(source.id ?? '', Math.floor(now.getTime() / STATUS_POLL_MS))}
        alt={`${source.name}: what’s playing now`} style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
      <div class="hero__top"><Pill overlay text={view.hero.pill.text} tone={view.hero.pill.tone} /></div>
      <div class="hero__foot"><div><div class="hero__title" id="hero-title">{source.name}</div></div></div>
    </section>
  );
}

function Hero({ view, settings, frames, now }: HeroProps) {
  const source = settings.settings.sources.find((s) => s.id === view.hero.sourceId);
  if (source?.kind === 'now_playing' && source.id) return <DrawnHero view={view} source={source} now={now} />;
  return <FrameHero view={view} source={source} sources={settings.settings.sources} frames={frames} />;
}

function FrameHero({ view, source, sources, frames }: { readonly view: DashboardView; readonly source: Source | undefined; readonly sources: readonly Source[]; readonly frames: Frames }) {
  const id = source?.id ?? null;
  useEffect(() => {
    if (id) frames.ensure(id);
  }, [id, frames]);
  const frame = id ? frames.get(id) : null;
  // No stream source and nothing playing: say so instead of a black square.
  if (!sources.some((s) => s.kind === 'stream') && (!source || !view.hero.live)) return <NoCameraHero view={view} />;
  const failed = source && frame?.phase === 'failed' ? frame : null;
  const label = source ? `${source.name} at its saved crop` : 'No source yet';
  return (
    <section class={`hero${view.hero.live ? '' : ' is-off'}`} aria-labelledby="hero-title">
      {source && frame?.phase === 'ready' ? (
        <CropImage class="hero__img" role="img" aria-label={label} url={frame.url} frame={frame.size} crop={(source.kind === 'stream' ? source.crop : null) ?? fullHeight(frame.size)} />
      ) : (
        <div class={`hero__img${frame?.phase === 'loading' ? ' skeleton' : ''}`} role={failed ? undefined : 'img'} aria-label={failed ? undefined : label} />
      )}
      {failed && source ? (
        <FrameFailed frame={failed} failedHint="Check the stream URL, then try again."
          sourceHref={source.kind === 'stream' ? `#/sources/${source.id}` : undefined} onRetry={() => void frames.grab(source.id ?? '')} />
      ) : null}
      <div class="hero__top">
        <Pill overlay text={view.hero.pill.text} tone={view.hero.pill.tone} />
        {source?.kind === 'stream' ? <a class="pill pill--overlay pill--plain" href={`#/sources/${source.id}`}>Edit crop</a> : null}
      </div>
      <div class="hero__foot">
        <div>
          <div class="hero__title" id="hero-title">{source?.name ?? 'No source'}</div>
          <div class="hero__sub">{view.hero.sub}</div>
        </div>
      </div>
    </section>
  );
}

/** Nothing to show yet: the install has no camera. The Gallery adds one. */
function NoCameraHero({ view }: { readonly view: DashboardView }) {
  return (
    <section class={`hero${view.hero.live ? '' : ' is-off'}`} aria-labelledby="hero-empty-title">
      <div class="hero__img" aria-hidden="true" />
      <div class="frame-state" role="status">
        {Icon.photo()}
        <h2 id="hero-empty-title">No camera: add one</h2>
        <p>Add a camera from the Gallery and it shows here.</p>
        <a class="btn btn--small btn--primary" href={hashFor({ page: 'gallery' })}>Open the Gallery</a>
      </div>
      <div class="hero__top"><Pill overlay text={view.hero.pill.text} tone={view.hero.pill.tone} /></div>
    </section>
  );
}

interface StatusCardProps {
  readonly view: DashboardView;
  readonly settings: RulesSettingsResponse;
  readonly frames: Frames;
  readonly busy: Action | null;
  readonly error: string | null;
  readonly playingSourceId: string | null;
  readonly onPlay: (sourceId: string) => void;
  readonly onStop: () => void;
  readonly onSkip: () => void;
  readonly openGallery: () => void;
}

function StatusCard({ view, settings, frames, busy, error, playingSourceId, onPlay, onStop, onSkip, openGallery }: StatusCardProps) {
  const { controls } = view;
  const meta = view.metaLinksToSettings
    ? <>Rules won’t start until they’re back on in <a href="#/settings">Settings</a>. Play now still works.</>
    : view.meta;
  return (
    <section class="card surface status" aria-labelledby="status-title" aria-live="polite">
      <div>
        <Pill text={view.pill.text} tone={view.pill.tone} />
        <h2 id="status-title">{view.headline.kind === 'route' ? <RouteLine route={view.headline.route} /> : view.headline.text}</h2>
        {view.until ? (
          <p class="status__until">{view.until.text}{view.until.small ? <> <small>{view.until.small}</small></> : null}</p>
        ) : null}
      </div>
      {view.line || meta ? (
        <p class="status__meta">
          {view.line ? <RouteLine route={view.line} quiet /> : null}
          {view.line && meta ? <br /> : null}
          {meta}
        </p>
      ) : null}
      {view.notice ? (
        <div class="notice notice--error" role="alert">{Icon.alert()}<div><strong>{view.notice.title}</strong>{view.notice.body}
          {view.notice.repair ? <div class="notice__actions" style={{ gridColumn: 'auto' }}>
            <a class="btn btn--primary btn--small" href={hashFor({ page: 'setup', mode: 'repair' })}>{Icon.refresh()}Re-pair</a></div> : null}</div></div>
      ) : null}
      {error ? (
        <div class="notice notice--error" role="alert">{Icon.alert()}<div><strong>That didn’t work</strong>{error}</div></div>
      ) : null}
      <div class="btn-row">
        <PlayMenu
          settings={settings}
          frames={frames}
          primary={controls.playPrimary}
          disabled={!controls.play || busy !== null}
          blockedReason={controls.playBlockedReason}
          busy={busy === 'play'}
          activeId={playingSourceId}
          onPick={onPlay}
        />
        {controls.stop ? <Button label="Stop" icon="stop" primary={controls.stopPrimary} disabled={busy !== null} busy={busy === 'stop'} onClick={onStop} /> : null}
        {controls.skip ? <Button label="Skip today" icon="skip" disabled={busy !== null} busy={busy === 'skip'} onClick={onSkip} /> : null}
        <GalleryButton onOpen={openGallery} />
      </div>
      {controls.playBlockedReason ? <p class="status__hint" id="play-blocked">{controls.playBlockedReason}</p> : null}
    </section>
  );
}

interface PlayMenuProps {
  readonly settings: RulesSettingsResponse;
  readonly frames: Frames;
  readonly primary: boolean;
  readonly disabled: boolean;
  /** Why Play now is off (setup not done); shown as a tooltip and as helper text. */
  readonly blockedReason: string | null;
  readonly busy: boolean;
  readonly activeId: string | null;
  readonly onPick: (sourceId: string) => void;
}

/** Play now always opens the source menu; choosing a source starts it at once. */
function PlayMenu({ settings, frames, primary, disabled, blockedReason, busy, activeId, onPick }: PlayMenuProps) {
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const sources = settings.settings.sources.filter((s) => s.id !== null);

  useEffect(() => {
    if (!open) return;
    wrap.current?.querySelector<HTMLButtonElement>('.menu__item')?.focus();
    const outside = (e: PointerEvent) => {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);

  const onKeyDown = (e: KeyboardEvent) => {
    const items = [...(wrap.current?.querySelectorAll<HTMLButtonElement>('.menu__item') ?? [])];
    const at = items.indexOf(document.activeElement as HTMLButtonElement);
    if (e.key === 'Escape') {
      e.preventDefault();
      setOpen(false);
      button.current?.focus();
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const step = e.key === 'ArrowDown' ? 1 : -1;
      items[(at + step + items.length) % items.length]?.focus();
    }
  };

  return (
    <div class="menu-wrap" ref={wrap} onKeyDown={onKeyDown}>
      <button
        ref={button}
        class={`btn${primary ? ' btn--primary' : ''}${busy ? ' is-busy' : ''}`}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        disabled={disabled || sources.length === 0}
        title={blockedReason ?? undefined}
        aria-describedby={blockedReason ? 'play-blocked' : undefined}
        onClick={() => setOpen(!open)}
      >
        {Icon.play()}Play now<span class="caret">{Icon.caret()}</span>
      </button>
      {open ? (
        <div class="menu" role="menu" aria-label="Play a source now">
          <div class="menu__head">Play a source now</div>
          {sources.map((s) => (
            <button
              key={s.id}
              class={`menu__item${s.id === activeId ? ' is-active' : ''}`}
              role="menuitem"
              type="button"
              onClick={() => {
                setOpen(false);
                if (s.id) onPick(s.id);
              }}
            >
              <Thumb source={s} frames={frames} class="thumb thumb--sm" />
              <span>{s.name}<small class="mono">{s.kind === 'stream' ? (s.camera_entity ?? hostOf(s.url ?? '')) : s.kind === 'card' ? 'Card' : 'Now Playing'}</small></span>
            </button>
          ))}
          <div class="menu__foot">Plays above every rule for 60 min, or until you stop it.</div>
        </div>
      ) : null}
    </div>
  );
}

const hostOf = (url: string): string => {
  try {
    return new URL(url).host;
  } catch {
    return '';
  }
};

function UpNext({ view }: { readonly view: DashboardView }) {
  return (
    <section class="card surface" aria-labelledby="next-title">
      <div class="card__head">
        <h3 id="next-title">Up next</h3>
        <span class="card__label">Higher rules win</span>
      </div>
      <div>
        {view.upNext.length === 0 ? <p class="secondary">No rules are on.</p> : null}
        {view.upNext.map((r) => (
          <div key={r.ruleId} class={`next-row${r.dim ? ' is-dim' : ''}`}>
            <Tile trigger={r.trigger} variant={r.tile} />
            <div class="next-row__body">
              <RouteLine route={{ lead: r.name, source: r.source, trigger: null }} />
              <span class="next-row__sub">{r.sub}</span>
            </div>
            <div class={`next-row__when${r.tone === 'live' ? ' is-live' : r.tone === 'error' ? ' is-error' : r.tone === 'wait' ? ' is-wait' : ''}`}>
              {r.when}{r.whenSub ? <small>{r.whenSub}</small> : null}
            </div>
          </div>
        ))}
      </div>
      <p class="card__foot"><a href="#/rules">Edit rules</a></p>
    </section>
  );
}

function Details({ view, appleTvs }: { readonly view: DashboardView; readonly appleTvs: readonly AppleTv[] }) {
  const { last, ha, rules, appleTvs: atv } = view.details;
  return (
    <ul class="list surface" aria-label="Details">
      <li>
        <span class="k">Last show</span>
        <span class="v">
          {last.when}
          {last.route ? <span class="v__line">{last.route.lead} → {last.route.source}</span> : null}
          <span class="v__line">{last.what}</span>
          {last.code ? <code>{last.code}</code> : null}
        </span>
      </li>
      <li>
        <span class="k">Home Assistant</span>
        <span class="v">
          {ha.tone === 'error' ? <span class="v--error"><span class="dot" />{ha.text}</span>
            : ha.tone === 'off' ? <span style={{ color: 'var(--text-3)' }}>{ha.text}</span>
              : <><span class="dot" />{ha.text}</>}
        </span>
      </li>
      {atv.key ? (
        <li>
          <span class="k">{atv.key}</span>
          <span class="v">
            {atv.lines.map((l, i) => {
              const device = appleTvs[i];
              if (!device) return null;
              const line = <NowLine key={device.id} atv={device} line={l.line} label={l.label} />;
              return l.repair ? <a key={device.id} href="#/settings" style={{ color: 'inherit' }}>{line}</a> : line;
            })}
          </span>
        </li>
      ) : null}
      <li><span class="k">Rules</span><span class="v">{rules}</span></li>
    </ul>
  );
}
