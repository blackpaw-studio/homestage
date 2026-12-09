// The source editor's Now Playing parts: the Apple TV pick list
// with each device's playing line, and the preview aside with the director's drawn frame.
// Styling, so a TDD exception; the words come from atvModel.ts.
import type { Api, AppleTv, HaPlayer } from '../api';
import { fmtTime } from '../format';
import { NowLine } from './AppleTv';
import { useSnapshot } from './CardPreview';
import { GroupFoot } from '../pages/common';
import { Icon } from './ui';

export interface AppleTvPickerProps {
  /** Null while the list loads. */
  readonly devices: readonly AppleTv[] | null;
  readonly value: string;
  readonly error: string | null;
  readonly onChange: (deviceId: string) => void;
}

export function AppleTvPicker({ devices, value, error, onChange }: AppleTvPickerProps) {
  const missing = value !== '' && devices !== null && !devices.some((d) => d.id === value);
  return (
    <section class="group" aria-labelledby="g-apple-tv">
      <h2 class="group__label" id="g-apple-tv">Apple TV</h2>
      <ul class="list surface">
        {devices === null ? <li><span class="k">Loading…</span></li> : devices.length === 0 ? (
          <li class="unset"><span class="tile">{Icon.box()}</span><b>No Apple TVs yet</b>
            <span>Add one in Settings, then pick it here.</span>
            <a class="btn btn--primary btn--small" href="#/apple-tvs/add">{Icon.plus()}Add Apple TV</a></li>
        ) : (
          <li class="picks-row">
            <ul class="picks" role="radiogroup" aria-label="Apple TV" aria-invalid={error ? 'true' : undefined}>
              {devices.map((d) => (
                <li key={d.id}>
                  <label class="pick">
                    <input type="radio" name="device" value={d.id} checked={value === d.id} onChange={() => onChange(d.id)} />
                    <span class="tile">{Icon.box()}</span>
                    <span class="pick__body"><span class="pick__title">{d.name}</span><NowLine atv={d} art={false} /></span>
                    <span class="pick__mark">{Icon.check()}</span>
                  </label>
                </li>
              ))}
            </ul>
          </li>
        )}
      </ul>
      <GroupFoot id="device-msg" error={error ?? (missing ? 'This Apple TV was removed. Pick another.' : null)}>
        One Apple TV per source. Add or re-pair Apple TVs in <a href="#/settings">Settings</a>.
      </GroupFoot>
    </section>
  );
}

export interface NowPlayingPreviewProps {
  readonly api: Api;
  /** The saved source's id; null until it's first saved. */
  readonly sourceId: string | null;
  /** The saved source's Apple TV. */
  readonly device: AppleTv | null;
  /** The saved source's HA media player, when it draws one: its name and live state. */
  readonly ha?: { readonly name: string; readonly player: HaPlayer | null } | null;
  readonly dirty: boolean;
  /** Changes on every save, so the preview redraws at once. */
  readonly version: number;
  readonly tz: string;
  readonly outputSize: string;
}

function haPreviewMeta(name: string, p: HaPlayer | null, at: Date, tz: string): string {
  if (!p || p.status !== 'connected') return `${name} isn’t available in Home Assistant. The card says so until it is.`;
  const playing = !!p.title?.trim() && ['playing', 'seeking', 'loading', 'paused'].includes(p.play_state);
  if (!playing) return `${name} is on, but nothing is playing. A rule that shows this source now gets the card above.`;
  return `Live from ${name} at ${fmtTime(at.toISOString(), tz)}; the bar moves once a second while it plays.`;
}

function previewMeta(device: AppleTv | null, at: Date, tz: string): string {
  if (!device) return 'The saved Apple TV isn’t paired anymore. Pick another and save.';
  if (device.status !== 'connected') return `${device.name} isn’t connected. The card says so until it reconnects.`;
  const np = device.now_playing;
  const playing = np && ['playing', 'seeking', 'loading', 'paused'].includes(np.play_state);
  if (!playing) return `${device.name} is on, but nothing is playing. A rule that shows this source now gets the card above.`;
  const art = np.has_artwork ? 'Artwork shown' : 'No artwork from this app';
  return `Live from ${device.name} at ${fmtTime(at.toISOString(), tz)}. ${art}; the bar moves once a second while it plays.`;
}

export function NowPlayingPreview({ api, sourceId, device, ha = null, dirty, version, tz, outputSize }: NowPlayingPreviewProps) {
  const { shot, problem, refresh } = useSnapshot(api, sourceId, version, sourceId !== null);
  if (!sourceId) {
    return (
      <section class="card surface card-preview" aria-live="polite" aria-label="Preview">
        <div class="card-preview__empty">{Icon.nowPlaying()}<b>No preview yet</b><p>Pick a player and the director draws what it’s playing here.</p></div>
        <div class="card-preview__head"><b>On the HomeView</b></div>
        <p class="card-preview__meta">{outputSize} · live once the source is saved</p>
      </section>
    );
  }
  const meta = dirty ? <><b>Save to update the preview.</b> This is the saved source.</>
    : problem ? <span class="meta--error">{problem}</span>
      : shot ? (ha ? haPreviewMeta(ha.name, ha.player, shot.at, tz) : previewMeta(device, shot.at, tz)) : 'Drawing the card…';
  return (
    <section class="card surface card-preview" aria-live="polite" aria-label="Preview">
      {shot ? <img class="card-preview__img" src={shot.url} alt={`Preview: what ${ha?.name ?? device?.name ?? 'the Apple TV'} is playing`} width={1088} height={1088} />
        : <div class="card-preview__empty skeleton" aria-hidden="true" />}
      <div class="card-preview__head">
        <b>On the HomeView</b>
        <button class="icon-btn" type="button" aria-label="Refresh preview" onClick={refresh}>{Icon.refresh()}</button>
      </div>
      <p class="card-preview__meta">{meta}</p>
    </section>
  );
}
