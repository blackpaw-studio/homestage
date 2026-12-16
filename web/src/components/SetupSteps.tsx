// The setup wizard's step cards. Pure views: the page owns
// the API calls and passes handlers in. Styling only, so no tests here (TDD exception).
import type { ComponentChildren } from 'preact';
import type { FoundReceiver, HostAddress } from '../api';
import {
  CLIENT_NAME_MAX, DEFAULT_CLIENT_NAME, PIN_LENGTH, STEP_NAMES, countdownLeft, deviceKind, groupReceivers,
  selectedReceiver, stepIndex, type WizardAction, type WizardState,
} from '../setupModel';
import { IpForm, PickRow as Pick, ScanStatus, ScanningGroup } from './PickList';
import { PinBoxes, PinMeta } from './PinEntry';
import { Steps } from './Steps';
import { Button, Icon, Notice } from './ui';

export interface StepHandlers {
  readonly rescan: () => void;
  readonly checkIp: () => void;
  readonly showCode: () => void;
  readonly finishPair: () => void;
  readonly back: () => void;
  readonly playTest: () => void;
  readonly commit: () => void;
}

export interface StepProps {
  readonly s: WizardState;
  readonly dispatch: (a: WizardAction) => void;
  readonly on: StepHandlers;
  readonly busy: boolean;
  readonly now: number;
}

interface CardProps {
  readonly s: WizardState;
  readonly head: ComponentChildren;
  readonly children: ComponentChildren;
  readonly actions?: ComponentChildren;
}

function Card({ s, head, children, actions }: CardProps) {
  return (
    <>
      <Steps names={STEP_NAMES} at={stepIndex(s)} doneLabel="Setup complete" />
      <section class="wz-card surface" aria-labelledby="wz-h">
        <div class="wz-head">{head}</div>
        {children}
        {s.error ? <Notice tone="error" title={s.error.title}>{s.error.body}</Notice> : null}
        {actions ? <div class="wz-actions">{actions}</div> : null}
      </section>
    </>
  );
}

const BackButton = ({ on, busy }: { readonly on: StepHandlers; readonly busy: boolean }) => (
  <Button label="Back" icon="back" disabled={busy} onClick={on.back} />
);

function ReceiverPick({ r, s, dispatch }: { readonly r: FoundReceiver; readonly s: WizardState; readonly dispatch: StepProps['dispatch'] }) {
  const kind = deviceKind(r);
  return (
    <Pick group="receiver" checked={s.selected === r.id} onPick={() => dispatch({ type: 'select', id: r.id })}
      tile={kind.icon} title={r.name} meta={<>{kind.label} · <span class="mono">{r.ip}</span></>} />
  );
}

// ---- 1 Find ------------------------------------------------------------------------------------

const MdnsDetails = () => (
  <details class="more">
    <summary>{Icon.chevron()}Technical details</summary>
    <div class="more__body">
      <p>The director finds receivers with mDNS (Bonjour), which only reaches devices on the same network segment.</p>
      <ul>
        <li>If the HomeView is on another VLAN, turn on an mDNS reflector or repeater on your router, or run the director on the HomeView’s network.</li>
        <li>Docker: the director needs host networking (<span class="mono">network_mode: host</span>) to see mDNS.</li>
      </ul>
    </div>
  </details>
);

const FindHead = ({ lede }: { readonly lede: string }) => (<><h1 id="wz-h">Find your HomeView</h1><p>{lede}</p></>);

export function FindStep({ s, dispatch, on, busy }: StepProps) {
  const notice = s.findNotice ? <Notice tone="info" title={s.findNotice} /> : null;
  if (s.find === 'scanning') {
    return (
      <Card s={s} head={<FindHead lede="Looking for AirPlay devices on this network…" />}
        actions={<Button primary label="Continue" disabled />}>
        {notice}
        <ScanningGroup />
      </Card>
    );
  }
  if (s.find === 'ip') return <FindIp {...{ s, dispatch, on, busy, now: 0 }} />;
  if (s.find === 'empty') {
    return (
      <Card s={s} head={<FindHead lede="We looked for AirPlay devices on this network." />}>
        {notice}
        <div class="wz-empty"><span class="tile">{Icon.noNet()}</span>
          <h2>No HomeView found</h2>
          <p>The director and your HomeView need to be on the same network. If they’re on different networks, your router has to pass device discovery between them.</p>
          <div class="btn-row">
            <Button label="Scan again" icon="refresh" disabled={busy} onClick={on.rescan} />
            <Button primary label="Enter IP instead" onClick={() => dispatch({ type: 'enterIp' })} />
          </div>
        </div>
        <MdnsDetails />
      </Card>
    );
  }
  const groups = groupReceivers(s.receivers);
  return (
    <Card s={s} head={<FindHead lede="These are the AirPlay devices on this network. Pick your HomeView." />}
      actions={<Button primary label="Continue" disabled={!s.selected} onClick={() => dispatch({ type: 'toPair' })} />}>
      {notice}
      {groups.homeview.length ? (
        <div class="pick-group"><div class="pick-group__label">HomeView</div>
          <ul class="picks">{groups.homeview.map((r) => <ReceiverPick key={r.id} r={r} s={s} dispatch={dispatch} />)}</ul></div>
      ) : null}
      {groups.other.length ? (
        <div class="pick-group"><div class="pick-group__label">Other AirPlay devices <span>May work, not supported</span></div>
          <ul class="picks">{groups.other.map((r) => <ReceiverPick key={r.id} r={r} s={s} dispatch={dispatch} />)}</ul></div>
      ) : null}
      <ScanStatus busy={busy} onEnterIp={() => dispatch({ type: 'enterIp' })} onRescan={on.rescan} />
    </Card>
  );
}

function FindIp({ s, dispatch, on, busy }: StepProps) {
  return (
    <Card s={s} head={<FindHead lede="Type your HomeView’s IP address. Your router’s list of devices shows it." />}
      actions={<><BackButton on={on} busy={busy} /><Button primary label="Continue" disabled /></>}>
      <IpForm label="HomeView’s IP address" value={s.ipText} error={s.ipError} busy={s.ipCheck !== null}
        busyText={`Checking ${s.ipText.trim()}…`}
        onChange={(text) => dispatch({ type: 'ipChanged', text })} onCheck={on.checkIp} />
      <span class="wz-note"><button class="link-btn" type="button" style={{ fontSize: 'inherit' }} onClick={on.rescan}>
        Search the network again</button></span>
    </Card>
  );
}

// ---- 2 Pair ------------------------------------------------------------------------------------

function ReceiverRow({ s, onChange }: { readonly s: WizardState; readonly onChange: () => void }) {
  const r = selectedReceiver(s);
  const name = r?.name ?? s.known?.name ?? 'Your HomeView';
  const repair = s.mode === 'repair';
  return (
    <div class="rcv"><span class="tile">{Icon.tv()}</span>
      <span class="rcv__body"><b>{name}</b>
        {s.pair === 'checking'
          ? <span class="checking"><span class="spin" aria-hidden="true" /><span>Checking your HomeView…</span></span>
          : r ? <span>{deviceKind(r).label} · <span class="mono">{r.ip}</span></span> : null}
      </span>
      {repair ? null : <Button small label="Change" onClick={onChange} />}
    </div>
  );
}

function PairReady({ s, dispatch, on, busy }: StepProps) {
  const repair = s.mode === 'repair';
  const name = selectedReceiver(s)?.name ?? s.known?.name ?? 'your HomeView';
  return (
    <Card s={s}
      head={<><h1 id="wz-h">{repair ? `Re-pair ${name}` : `Pair with ${name}`}</h1><p>Your HomeView will show a 4-digit code. Then you type it here.</p></>}
      actions={<>{repair ? null : <BackButton on={on} busy={busy} />}
        <Button primary label="Show code on HomeView" icon="tv" busy={busy} disabled={s.pair === 'checking' || !s.selected} onClick={on.showCode} /></>}>
      <ReceiverRow s={s} onChange={on.back} />
      {repair ? (
        <Notice tone="info" title="The current pairing keeps working">
          Nothing changes until the new pairing passes the test picture. If you cancel, everything stays as it was.
        </Notice>
      ) : (
        <div class="tvhint" aria-hidden="true"><div class="tvhint__screen"><small>Code on your HomeView</small>
          <div class="tvhint__digits"><i /><i /><i /><i /></div></div></div>
      )}
      <p class="wz-note">{Icon.info()}<span>Anything playing on the HomeView stops while you pair. Rules start again when setup is done.</span></p>
      <details class="more">
        <summary>{Icon.chevron()}Advanced</summary>
        <div class="more__body more__body--field"><div class="field">
          <label for="wz-client-name">Pairing name</label>
          <input class="input input--text" id="wz-client-name" type="text" maxLength={CLIENT_NAME_MAX} autocomplete="off"
            value={s.clientName} placeholder={DEFAULT_CLIENT_NAME} aria-describedby="wz-client-name-hint"
            onInput={(e) => dispatch({ type: 'nameChanged', text: e.currentTarget.value })} />
          <p class="field__msg" id="wz-client-name-hint">The name your HomeView lists this pairing under.</p>
        </div></div>
      </details>
    </Card>
  );
}

function PairPin({ s, dispatch, on, busy, now }: StepProps) {
  const submit = (e: Event) => {
    e.preventDefault();
    if (s.pin.length === PIN_LENGTH && s.pair === 'pin') on.finishPair();
  };
  const newCode = <Button primary small label="Show a new code" icon="tv" busy={busy} onClick={on.showCode} />;
  return (
    <Card s={s} head={<><h1 id="wz-h">Type the code on your HomeView</h1><p>Your HomeView is showing a 4-digit code now.</p></>}
      actions={<><BackButton on={on} busy={busy} />
        <Button primary type="submit" label="Pair" busy={busy && s.pair === 'pin'} disabled={s.pair !== 'pin' || s.pin.length < PIN_LENGTH}
          onClick={on.finishPair} /></>}>
      <form onSubmit={submit}>
        <PinBoxes pin={s.pin} entering={s.pair === 'pin'} wrong={s.pair === 'wrong'} codeShownAt={s.codeShownAt}
          label="4-digit code from your HomeView" onPin={(pin) => dispatch({ type: 'pinChanged', pin })} />
      </form>
      {s.pair === 'pin' ? <PinMeta now={now} codeShownAt={s.codeShownAt} busy={busy} onNewCode={on.showCode} /> : null}
      {s.pair === 'wrong' ? (
        <Notice tone="error" title="That code didn’t match" actions={newCode}>Your HomeView needs to show a new code before you try again.</Notice>
      ) : null}
      {s.pair === 'expired' ? (
        <Notice tone="error" title="That code expired" actions={newCode}>Show a new code on your HomeView, then type it here.</Notice>
      ) : null}
    </Card>
  );
}

export const PairStep = (p: StepProps) => (p.s.pair === 'ready' || p.s.pair === 'checking' ? <PairReady {...p} /> : <PairPin {...p} />);

// ---- 3 Network ---------------------------------------------------------------------------------

export function NetworkStep({ s, dispatch, on, busy }: StepProps) {
  const name = selectedReceiver(s)?.name ?? 'your HomeView';
  const ip = selectedReceiver(s)?.ip;
  const match = s.network?.recommended ?? null;
  const meta = (a: HostAddress) => <>{a.same_network ? `Same network as ${name}` : 'Another network'} · <span class="mono">{a.interface}</span></>;
  return (
    <Card s={s}
      head={<><h1 id="wz-h">Pick the streaming address</h1>
        <p>This is the address your HomeView streams video from.{match ? <> We picked the one on the same network as <b>{name}</b>.</> : null}</p></>}
      actions={<><BackButton on={on} busy={busy} /><Button primary label="Continue" disabled={!s.bindIp} onClick={on.playTest} /></>}>
      {match ? null : (
        <Notice tone="info" title={`None of these is on ${name}’s network`}>
          Video may not reach it. Pick the one your router can route to{ip ? <> <span class="mono">{ip}</span></> : ' it'}, then check with the test picture.
        </Notice>
      )}
      <div class="pick-group"><div class="pick-group__label">This director’s addresses</div>
        <ul class="picks">
          {(s.network?.addresses ?? []).map((a) => (
            <Pick key={a.ip} group="bind-ip" mono checked={s.bindIp === a.ip} onPick={() => dispatch({ type: 'pickAddress', ip: a.ip })}
              title={<>{a.ip}{a.ip === match ? <span class="tag tag--rec">Recommended</span> : null}</>} meta={meta(a)} />
          ))}
        </ul></div>
      {match ? <p class="wz-note">{Icon.info()}<span>Only pick another one if you know your HomeView can’t reach the recommended address.</span></p> : null}
    </Card>
  );
}

// ---- 4 Test ------------------------------------------------------------------------------------

const clock = (ms: number) => new Date(ms).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });

/** A small drawing of the card the director is playing (the real one is on the TV). */
const TestMini = ({ s, now }: { readonly s: WizardState; readonly now: number }) => (
  <div class="test__frame test-mini" role="img" aria-label={`The test picture: HomeStage is connected, sent at ${clock(now)}`}>
    <span class="test-mini__badge">{Icon.check()}</span>
    <b>HomeStage is connected</b>
    <span class="test-mini__field">Paired as {s.clientName.trim() || DEFAULT_CLIENT_NAME}</span>
    <span class="test-mini__time">{clock(now)}</span>
  </div>
);

function AddressRow({ s, dispatch }: { readonly s: WizardState; readonly dispatch: StepProps['dispatch'] }) {
  const name = selectedReceiver(s)?.name ?? 'your HomeView';
  const same = s.network?.addresses.find((a) => a.ip === s.bindIp)?.same_network ?? false;
  const meta = s.networkSkipped ? (s.network?.fixed ? 'Set in your config file' : 'This director’s only address')
    : same ? `Same network as ${name}` : 'Another network';
  return (
    <div class="test-addr"><span class="tile">{Icon.net()}</span>
      <span class="rcv__body"><span>Streaming from</span><b class="mono">{s.bindIp}</b></span>
      <span class="test-addr__meta">{meta}</span>
      {s.networkSkipped ? null : <Button small label="Change" onClick={() => dispatch({ type: 'back' })} />}
    </div>
  );
}

/** The server's default test length; the rail is scaled to it. */
const TEST_SECONDS = 15;

function Countdown({ s, now, onReplay }: { readonly s: WizardState; readonly now: number; readonly onReplay: () => void }) {
  if (s.test === 'starting') {
    return <div class="countdown"><div class="countdown__rail" /><div class="countdown__label"><b>Starting…</b><span /></div></div>;
  }
  const left = countdownLeft(s, now);
  const width = s.test === 'playing' ? `${(left / Math.max(left, TEST_SECONDS)) * 100}%` : '0%';
  return (
    <div class="countdown">
      <div class="countdown__rail"><div class="countdown__fill" style={{ width }} /></div>
      <div class="countdown__label">
        {s.test === 'playing' ? <><b>Playing</b><span>{left} s left</span></>
          : <button class="link-btn" type="button" onClick={onReplay}>Play again</button>}
      </div>
    </div>
  );
}

function TestDont({ s, on, busy }: StepProps) {
  const only = s.networkSkipped;
  return (
    <Card s={s} head={<><h1 id="wz-h">Let’s get the picture showing</h1><p>Check these, then play the test again.</p></>}
      actions={<><BackButton on={on} busy={busy} /><Button primary label="Play test again" icon="refresh" busy={busy} onClick={on.playTest} /></>}>
      <ul class="tips">
        <li><span class="tile">{Icon.sun()}</span><div><b>Is the HomeView awake?</b><p>Wake it with its remote, and make sure it’s not showing another app’s video.</p></div></li>
        <li><span class="tile">{Icon.net()}</span><div><b>Same network</b><p>The director and the HomeView need to reach each other. They’re easiest on the same network.</p></div></li>
        <li><span class="tile">{Icon.plug()}</span><div><b>{only ? 'Check the address' : 'Try another address'}</b>
          <p>{only
            ? <>The HomeView streams from <span class="mono">{s.bindIp}</span>, this director’s only address. Make sure the HomeView can reach it.</>
            : <>The HomeView streams from <span class="mono">{s.bindIp}</span>. Go back to pick a different one.</>}</p></div></li>
      </ul>
    </Card>
  );
}

export function TestStep(p: StepProps) {
  const { s, dispatch, on, busy, now } = p;
  if (s.test === 'dont') return <TestDont {...p} />;
  const waiting = s.test === 'starting';
  return (
    <Card s={s} head={<><h1 id="wz-h">Look at your HomeView</h1><p>Playing a test picture on your HomeView… Do you see it?</p></>}
      actions={<BackButton on={on} busy={busy} />}>
      <div class="test">
        <TestMini s={s} now={now} />
        <div class="test__side">
          {waiting ? <span class="pill pill--busy">Starting</span> : s.test === 'playing' ? <span class="pill pill--live">On your HomeView now</span> : null}
          <p class="secondary">It says <b style={{ color: 'var(--text)' }}>HomeStage is connected</b> with the time. Video can take a few seconds to start.</p>
          <Countdown s={s} now={now} onReplay={on.playTest} />
        </div>
      </div>
      <AddressRow s={s} dispatch={dispatch} />
      <div class="answer">
        <Button label="I don’t" disabled={waiting || busy} onClick={() => dispatch({ type: 'dont' })} />
        <Button primary label="I see it" icon="check" disabled={waiting} busy={busy} onClick={on.commit} />
      </div>
    </Card>
  );
}

// ---- Done --------------------------------------------------------------------------------------

export function DoneStep({ s }: { readonly s: WizardState }) {
  const name = selectedReceiver(s)?.name ?? s.known?.name ?? 'Your HomeView';
  return (
    <>
      <Steps names={STEP_NAMES} at={stepIndex(s)} doneLabel="Setup complete" />
      <section class="wz-card surface" aria-labelledby="wz-h"><div class="done">
        <span class="done__mark">{Icon.check()}</span>
        <h1 id="wz-h">You’re all set</h1>
        <p>{name} is paired as <b style={{ color: 'var(--text)' }}>{s.clientName.trim() || DEFAULT_CLIENT_NAME}</b>. Your rules are running again.</p>
        <div class="btn-row"><a class="btn" href="#/settings">Settings</a><a class="btn btn--primary" href="#/">Go to dashboard</a></div>
      </div></section>
    </>
  );
}
