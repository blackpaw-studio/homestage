// Settings → Receiver and the app-wide setup banner. Views only; the wizard does the work. Styling, so a TDD exception.
import type { ReceiverInfo } from '../api';
import { hashFor } from '../navigation';
import { Icon } from './ui';

const Row = ({ k, v, mono = false, quiet = false }: { readonly k: string; readonly v: string | null; readonly mono?: boolean; readonly quiet?: boolean }) => (
  <li><span class="k">{k}</span><span class={`v${mono ? ' mono' : ''}${quiet ? ' is-quiet' : ''}`}>{v ?? '—'}</span></li>
);

function Details({ r, quiet }: { readonly r: ReceiverInfo; readonly quiet: boolean }) {
  return (
    <>
      <li class="rcv-row"><span class="tile">{Icon.tv()}</span>
        <span class="rcv__body"><b>{r.name ?? 'HomeView'}</b><span>{r.model?.startsWith('HomeAccessory') || !r.model ? 'HomeView' : r.model} · Paired</span></span></li>
      <Row k="Address" v={r.ip} mono quiet={quiet} />
      <Row k="Streams from" v={r.bind_ip} mono quiet={quiet} />
      <Row k="Listed on your HomeView as" v={r.client_name} quiet={quiet} />
    </>
  );
}

const ManagedMore = () => (
  <details class="more">
    <summary>{Icon.chevron()}Which settings?</summary>
    <div class="more__body"><p>Any of these takes over from the setup in this page:</p>
      <ul>
        <li><span class="mono">HOMEVIEW_CREDS_FILE</span> or <span class="mono">HOMEVIEW_CREDS</span></li>
        <li><span class="mono">device</span> (with its <span class="mono">airplay_service</span>) in the YAML config</li>
      </ul>
      <p><span class="mono">hls.bind_ip</span> on its own doesn’t take over: it only fixes the streaming address.</p></div>
  </details>
);

export function ReceiverGroup({ receiver }: { readonly receiver: ReceiverInfo | null }) {
  const body = () => {
    if (!receiver) return { list: <li><span class="k">Loading…</span></li>, foot: null, more: null };
    if (receiver.managed_by_config) {
      return {
        list: <><Details r={receiver} quiet /><li class="locked">{Icon.lock()}<span><b>Managed by your config file</b></span></li></>,
        foot: 'The receiver is set in the director’s config file or environment, so it can’t be changed here. Edit it there and restart the director.',
        more: <ManagedMore />,
      };
    }
    if (!receiver.configured) {
      return {
        list: (
          <li class="unset"><span class="tile">{Icon.tv()}</span>
            <b>No HomeView set up yet</b><span>Pair the director with your HomeView so your rules can play on it.</span>
            <a class="btn btn--primary" href={hashFor({ page: 'setup', mode: 'first' })}>Set up your HomeView</a></li>
        ),
        foot: 'It takes four short steps. Have your HomeView on and nearby.',
        more: null,
      };
    }
    return {
      list: (
        <><Details r={receiver} quiet={false} />
          <li class="actions-row">
            <a class="btn btn--small" href={hashFor({ page: 'setup', mode: 'repair' })}>{Icon.refresh()}Re-pair</a>
            <a class="btn btn--small" href={hashFor({ page: 'setup', mode: 'switch' })}>{Icon.tv()}Switch receiver</a>
          </li></>
      ),
      foot: 'Re-pair if the HomeView stops showing video from the director. The current pairing keeps working until the new one passes its test picture.',
      more: null,
    };
  };
  const { list, foot, more } = body();
  return (
    <section class="group" aria-labelledby="g-receiver">
      <h2 class="group__label" id="g-receiver">Receiver</h2>
      <ul class="list surface">{list}</ul>
      {foot ? <p class="group__foot">{foot}</p> : null}
      {more}
    </section>
  );
}

/** Shown at the top of every page while no receiver is set up (hidden on /setup). */
export const SetupBanner = () => (
  <div class="setup-banner surface" role="status">
    <span class="tile">{Icon.tv()}</span>
    <div><strong>Set up your HomeView</strong><span>Rules won’t play until the director is paired with your HomeView.</span></div>
    <a class="btn btn--primary btn--small" href={hashFor({ page: 'setup', mode: 'first' })}>Set up</a>
  </div>
);
