// Add Apple TV's step cards, built on the wizard's shared pick
// list, PIN entry and step bar. Pure views: the page owns the API calls and passes handlers in.
// Styling only, so no tests here (TDD exception); what shows is decided in addAtvModel.ts.
import type { ComponentChildren } from 'preact';
import type { AppleTv, FoundAppleTv } from '../api';
import { STEP_NAMES, selectedFound, stepIndex, type AddAction, type AddState } from '../addAtvModel';
import { hashFor } from '../navigation';
import { PIN_LENGTH } from '../setupModel';
import { NowLine } from './AppleTv';
import { IpForm, PickRow, ScanStatus, ScanningGroup } from './PickList';
import { PinBoxes, PinMeta } from './PinEntry';
import { Steps } from './Steps';
import { Button, Icon, Notice } from './ui';

export interface AddHandlers {
  readonly rescan: () => void;
  readonly checkIp: () => void;
  readonly showCode: () => void;
  readonly finish: () => void;
  readonly skip: () => void;
  readonly back: () => void;
}

export interface AddStepProps {
  readonly s: AddState;
  readonly dispatch: (a: AddAction) => void;
  readonly on: AddHandlers;
  readonly busy: boolean;
  readonly now: number;
  /** The name the Apple TV lists the pairing under: the receiver's pairing name. */
  readonly clientName: string;
}

interface CardProps {
  readonly s: AddState;
  readonly head: ComponentChildren;
  readonly children: ComponentChildren;
  readonly actions?: ComponentChildren;
}

function Card({ s, head, children, actions }: CardProps) {
  return (
    <>
      <Steps names={STEP_NAMES} at={stepIndex(s)} doneLabel="Apple TV added" />
      <section class="wz-card surface" aria-labelledby="wz-h">
        <div class="wz-head">{head}</div>
        {children}
        {s.error ? <Notice tone="error" title={s.error.title}>{s.error.body}</Notice> : null}
        {actions ? <div class="wz-actions">{actions}</div> : null}
      </section>
    </>
  );
}

const BackButton = ({ on, busy }: { readonly on: AddHandlers; readonly busy: boolean }) => (
  <Button label="Back" icon="back" disabled={busy} onClick={on.back} />
);

const meta = (a: FoundAppleTv) => <>{a.model ?? 'Apple TV'} · <span class="mono">{a.ip}</span></>;

// ---- Find --------------------------------------------------------------------------------------

const FindHead = ({ lede }: { readonly lede: string }) => (<><h1 id="wz-h">Find your Apple TV</h1><p>{lede}</p></>);

export function FindStep({ s, dispatch, on, busy }: AddStepProps) {
  if (s.find === 'scanning') {
    return (
      <Card s={s} head={<FindHead lede="Looking for Apple TVs on this network…" />} actions={<Button primary label="Continue" disabled />}>
        <ScanningGroup />
      </Card>
    );
  }
  if (s.find === 'ip') {
    return (
      <Card s={s} head={<FindHead lede="Type your Apple TV’s IP address. Your router’s list of devices shows it." />}
        actions={<><BackButton on={on} busy={busy} /><Button primary label="Continue" disabled /></>}>
        <IpForm label="Apple TV’s IP address" value={s.ipText} error={s.ipError} busy={s.ipCheck !== null}
          busyText={`Checking ${s.ipText.trim()}…`}
          onChange={(text) => dispatch({ type: 'ipChanged', text })} onCheck={on.checkIp} />
        <span class="wz-note"><button class="link-btn" type="button" style={{ fontSize: 'inherit' }} onClick={on.rescan}>
          Search the network again</button></span>
      </Card>
    );
  }
  if (s.find === 'empty') {
    return (
      <Card s={s} head={<FindHead lede="We looked for Apple TVs on this network." />}>
        <div class="wz-empty"><span class="tile">{Icon.noNet()}</span>
          <h2>No Apple TV found</h2>
          <p>Make sure the Apple TV is on and on the same network as the director. An Apple TV that’s asleep still shows up; one that’s unplugged doesn’t.</p>
          <div class="btn-row">
            <Button label="Scan again" icon="refresh" disabled={busy} onClick={on.rescan} />
            <Button primary label="Enter IP instead" onClick={() => dispatch({ type: 'enterIp' })} />
          </div>
        </div>
      </Card>
    );
  }
  return (
    <Card s={s} head={<FindHead lede="These are the Apple TVs on this network. Pick the one whose playing you want to show." />}
      actions={<Button primary label="Continue" disabled={!s.selected} onClick={() => dispatch({ type: 'toPair' })} />}>
      <div class="pick-group"><div class="pick-group__label">Apple TV</div>
        <ul class="picks">
          {s.apple_tvs.map((a) => (
            <PickRow key={a.id} group="atv" tile="box" checked={s.selected === a.id} added={a.added}
              onPick={() => dispatch({ type: 'select', id: a.id })} title={a.name} meta={meta(a)} />
          ))}
        </ul></div>
      <ScanStatus busy={busy} onEnterIp={() => dispatch({ type: 'enterIp' })} onRescan={on.rescan} />
      <p class="wz-note">{Icon.info()}<span>Next you’ll type <b>two short codes</b> from the Apple TV’s screen, one after the other.</span></p>
    </Card>
  );
}

// ---- Pair: the two-code plan ---------------------------------------------------------------------

function Summary({ s, on }: { readonly s: AddState; readonly on: AddHandlers }) {
  const found = selectedFound(s);
  return (
    <div class="rcv"><span class="tile">{Icon.box()}</span>
      <span class="rcv__body"><b>{s.target?.name ?? 'Your Apple TV'}</b>{found ? <span>{meta(found)}</span> : null}</span>
      {s.mode === 'add' ? <Button small label="Change" onClick={on.back} /> : null}
    </div>
  );
}

function Codes({ at, appList }: { readonly at: number; readonly appList: boolean }) {
  const row = (i: number, title: string, what: string) => {
    const state = at < 0 ? '' : i < at ? 'Done' : i === at ? 'Now' : 'Next';
    const cls = at < 0 ? undefined : i < at ? 'is-done' : i === at ? 'is-now' : undefined;
    return <li class={cls}><div><b>{title}</b><p>{what}</p></div><span class="codes__state">{state}</span></li>;
  };
  return (
    <ol class="codes" aria-label={appList ? 'Two codes' : 'One code'}>
      {row(0, 'AirPlay code', 'Lets the director see what’s playing: artwork, title and progress.')}
      {appList ? row(1, 'App list code', 'Lets you choose which apps show the card.') : null}
    </ol>
  );
}

export function PairStep({ s, on, busy, clientName }: AddStepProps) {
  const appList = s.target?.companion ?? true;
  const repair = s.mode === 'repair';
  const title = repair ? `Re-pair ${s.target?.name ?? 'your Apple TV'}` : appList ? 'Two codes, once' : 'One code';
  const lede = appList
    ? 'Your Apple TV shows two 4-digit codes, one after the other. You type each one here. You won’t need them again.'
    : 'Your Apple TV shows a 4-digit code. You type it here. You won’t need it again.';
  return (
    <Card s={s} head={<><h1 id="wz-h">{title}</h1><p>{lede}</p></>}
      actions={<>{s.mode === 'add' ? <BackButton on={on} busy={busy} /> : null}
        <Button primary label="Show first code" icon="tv" busy={busy} disabled={s.busy} onClick={on.showCode} /></>}>
      <Summary s={s} on={on} />
      {s.busy ? (
        <Notice tone="info" title="Another pairing is running"
          actions={<Button small label="Try again" onClick={() => on.showCode()} />}>
          Someone is pairing the HomeView or an Apple TV right now. Only one pairing can run at a time; try again when it’s done.
        </Notice>
      ) : null}
      {s.code === 'expired' ? (
        <Notice tone="error" title="That code expired">Nothing was saved. Show the first code to start again.</Notice>
      ) : null}
      {repair ? (
        <Notice tone="info" title="The current pairing keeps working">Nothing changes until both codes pass. If you cancel, everything stays as it was.</Notice>
      ) : null}
      <Codes at={-1} appList={appList} />
      <p class="wz-note">{Icon.info()}<span>The Apple TV lists this pairing as <b>{clientName}</b>, the same name as your HomeView’s.</span></p>
    </Card>
  );
}

// ---- Code 1 and Code 2 -----------------------------------------------------------------------------

const CodeOf = ({ n }: { readonly n: 1 | 2 }) => (
  <span class="code-of" aria-hidden="true"><i class="is-on" /><i class={n === 2 ? 'is-on' : undefined} />Code {n} of 2</span>
);

function PinArea({ s, dispatch, on, busy, now }: AddStepProps) {
  const entering = s.code === 'pin';
  const submit = (e: Event) => {
    e.preventDefault();
    if (entering && s.pin.length === PIN_LENGTH) on.finish();
  };
  return (
    <>
      <form onSubmit={submit}>
        <PinBoxes pin={s.pin} entering={entering} wrong={s.code === 'wrong'} codeShownAt={s.codeShownAt}
          label="4-digit code from your Apple TV" onPin={(pin) => dispatch({ type: 'pinChanged', pin })} />
      </form>
      {entering ? <PinMeta now={now} codeShownAt={s.codeShownAt} busy={busy} onNewCode={on.showCode} /> : null}
      {s.code === 'starting' ? <p class="pin-meta" role="status"><span>Showing a code on the Apple TV…</span></p> : null}
    </>
  );
}

const NewCode = ({ on, busy }: { readonly on: AddHandlers; readonly busy: boolean }) => (
  <Button primary small label="Show a new code" icon="tv" busy={busy} onClick={on.showCode} />
);

export function Code1Step(p: AddStepProps) {
  const { s, on, busy } = p;
  const name = s.target?.name ?? 'Your Apple TV';
  return (
    <Card s={s} head={<>{s.target?.companion ? <CodeOf n={1} /> : null}<h1 id="wz-h">Type the AirPlay code</h1>
      <p><b>{name}</b> is showing a 4-digit code now.</p></>}
      actions={<><BackButton on={on} busy={busy} />
        <Button primary label={s.target?.companion ? 'Continue' : 'Finish'} busy={busy && s.code === 'pin'}
          disabled={s.code !== 'pin' || s.pin.length < PIN_LENGTH} onClick={on.finish} /></>}>
      <PinArea {...p} />
      {s.code === 'wrong' ? (
        <Notice tone="error" title="That code didn’t match" actions={<NewCode on={on} busy={busy} />}>
          The Apple TV needs to show a new code before you try again.
        </Notice>
      ) : null}
    </Card>
  );
}

export function Code2Step(p: AddStepProps) {
  const { s, on, busy } = p;
  const name = s.target?.name ?? 'your Apple TV';
  const alone = s.mode === 'companion';
  return (
    <Card s={s}
      head={<>{alone ? null : <CodeOf n={2} />}<h1 id="wz-h">{alone ? 'Pair the app list' : 'One more code'}</h1>
        <p>{alone ? <><b>{name}</b> shows a 4-digit code for its app list.</> : <>A new code is on <b>{name}</b>. This one is for the app list.</>}</p></>}
      actions={<>{alone ? null : <BackButton on={on} busy={busy} />}
        {alone ? null : <button class="link-btn skip-link" type="button" disabled={busy} onClick={on.skip}>Skip — any app will count</button>}
        <Button primary label="Finish" busy={busy && s.code === 'pin'} disabled={s.code !== 'pin' || s.pin.length < PIN_LENGTH} onClick={on.finish} /></>}>
      {alone ? null : (
        <div class="ok-line" role="status"><span class="mark">{Icon.check()}</span>
          <span><b>AirPlay code accepted.</b> The director can already see what’s playing.</span></div>
      )}
      <PinArea {...p} />
      {s.code === 'wrong' ? (
        <Notice tone="error" title="That code didn’t match" actions={<NewCode on={on} busy={busy} />}>
          {alone ? 'Show a new code and try again.' : 'The AirPlay code still counts. Show a new app list code and try again.'}
        </Notice>
      ) : null}
      {s.code === 'expired' ? (
        <Notice tone="error" title="That code expired" actions={<NewCode on={on} busy={busy} />}>Show a new code on the Apple TV, then type it here.</Notice>
      ) : null}
      {s.code === 'ready' ? (
        <div class="btn-row"><Button primary label="Show code" icon="tv" busy={busy} disabled={s.busy} onClick={on.showCode} /></div>
      ) : null}
      {s.busy ? <Notice tone="info" title="Another pairing is running">Only one pairing can run at a time; try again when it’s done.</Notice> : null}
    </Card>
  );
}

// ---- Done ------------------------------------------------------------------------------------------

export interface DoneProps {
  readonly s: AddState;
  readonly atv: AppleTv | null;
  /** How many apps the paired app list has, once loaded. */
  readonly appCount: number | null;
}

export function DoneStep({ s, atv, appCount }: DoneProps) {
  const name = atv?.name ?? s.target?.name ?? 'Your Apple TV';
  const apps = appCount === null ? 'its apps' : `its ${appCount} app${appCount === 1 ? '' : 's'}`;
  return (
    <>
      <Steps names={STEP_NAMES} at={stepIndex(s)} doneLabel="Apple TV added" />
      <section class="wz-card surface" aria-labelledby="wz-h"><div class="done">
        <span class="done__mark">{Icon.check()}</span>
        <h1 id="wz-h">{name} is ready</h1>
        <p>{s.appList ? `It’s paired for what’s playing and for ${apps}.`
          : 'It’s paired for what’s playing. Pair the app list in Settings to filter by app.'}</p>
        {atv ? <NowLine atv={atv} /> : null}
        <div class="btn-row"><a class="btn" href="#/settings">Back to Settings</a>
          {s.mode === 'add' && s.deviceId ? (
            <a class="btn btn--primary" href={hashFor({ page: 'source', id: 'new', appleTv: s.deviceId })}>{Icon.plus()}Make a Now Playing source</a>
          ) : null}
        </div>
      </div></section>
    </>
  );
}
