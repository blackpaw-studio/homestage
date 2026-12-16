// /setup: the receiver setup wizard. This page owns the API calls and feeds their results to the
// pure reducer in setupModel.ts; the step views are in components/SetupSteps.tsx.
import { useEffect, useReducer, useRef, useState } from 'preact/hooks';
import { ApiError, type Api, type ReceiverInfo } from '../api';
import { DoneStep, FindStep, NetworkStep, PairStep, TestStep, type StepHandlers } from '../components/SetupSteps';
import { Button, Icon } from '../components/ui';
import type { SetupMode } from '../navigation';
import { PIN_LENGTH, SESSION_TTL_MS, initWizard, pairingName, reduce, type WizardAction } from '../setupModel';

/** How often the countdowns redraw. */
const TICK_MS = 250;
const IPV4 = /^(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)$/;

export interface SetupWizardProps {
  readonly api: Api;
  readonly mode: SetupMode;
  readonly receiver: ReceiverInfo;
  readonly go: (hash: string) => void;
  /** After a commit: reload the receiver and status so the rest of the app sees it. */
  readonly onChanged: () => void;
}

const codeOf = (e: unknown): string => (e instanceof ApiError && e.code ? e.code : 'error');

/** A clock for the countdowns that only runs while one is showing. */
function useTicker(running: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return undefined;
    setNow(Date.now());
    const id = setInterval(() => setNow(Date.now()), TICK_MS);
    return () => clearInterval(id);
  }, [running]);
  return now;
}

export function SetupWizard({ api, mode, receiver, go, onChanged }: SetupWizardProps) {
  const [s, dispatch] = useReducer(reduce, undefined, () => initWizard(mode, receiver));
  const [busy, setBusy] = useState(false);
  const ipTokens = useRef(0);
  const fail = (e: unknown) => dispatch({ type: 'failed', code: codeOf(e) });
  const act = async (fn: () => Promise<void>) => {
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };

  // Leaving mid-session (Back button, another tab of the app) puts the old receiver back now
  // rather than when the session times out.
  const open = useRef<string | null>(null);
  open.current = s.step === 'done' ? null : s.sessionId;
  useEffect(() => () => {
    if (open.current) void api.abortReceiver().catch(() => undefined);
  }, [api]);

  useScan(api, s.step === 'find' && s.find === 'scanning' && !s.managed, dispatch);
  useRepairCheck(api, s.pair === 'checking' ? s.known?.ip ?? null : null, dispatch);
  useTestRun(api, s.step === 'test' && s.test === 'starting' ? { sessionId: s.sessionId, bindIp: s.bindIp } : null, dispatch);

  const now = useTicker(s.test === 'playing' || (s.step === 'pair' && s.pair === 'pin'));
  useEffect(() => {
    if (s.test === 'playing' && s.testEndsAt !== null && now >= s.testEndsAt) dispatch({ type: 'testEnded' });
    if (s.step === 'pair' && s.pair === 'pin' && s.codeShownAt !== null && now >= s.codeShownAt + SESSION_TTL_MS) {
      dispatch({ type: 'failed', code: 'expired' });
    }
  }, [now, s.test, s.testEndsAt, s.step, s.pair, s.codeShownAt]);

  const on: StepHandlers = {
    rescan: () => dispatch({ type: 'scanStarted' }),
    checkIp: async () => {
      if (s.ipCheck !== null) return; // one check at a time
      const ip = s.ipText.trim();
      if (!IPV4.test(ip)) return dispatch({ type: 'failed', code: 'bad_ip' });
      const token = ++ipTokens.current;
      dispatch({ type: 'ipCheckStarted', token });
      try {
        dispatch({ type: 'ipChecked', token, ip, found: await api.scanReceiver(ip) });
      } catch (e) {
        if (token === ipTokens.current) fail(e); // a newer check owns the screen now
      }
    },
    showCode: () => act(async () => {
      if (!s.selected) return;
      const sessionId = await api.pairStart(s.selected, pairingName(s.clientName), s.sessionId ?? undefined);
      dispatch({ type: 'codeShown', sessionId, at: Date.now() });
    }),
    finishPair: () => act(async () => {
      if (!s.sessionId || s.pin.length !== PIN_LENGTH) return;
      await api.pairFinish(s.sessionId, s.pin);
      dispatch({ type: 'paired' });
      dispatch({ type: 'networkLoaded', network: await api.receiverInterfaces() });
    }),
    back: () => act(async () => {
      // Leaving Pair for Find ends the session (the TV stops showing its code), so picking
      // another receiver starts a fresh one instead of re-pairing the old pick.
      if (s.step === 'pair' && s.sessionId) await api.pairCancel();
      dispatch({ type: 'back' });
    }),
    playTest: () => dispatch({ type: 'testStarting' }),
    commit: () => act(async () => {
      if (!s.sessionId) return;
      await api.commitReceiver(s.sessionId);
      dispatch({ type: 'committed' });
      onChanged();
    }),
  };

  const leave = () => act(async () => {
    if (open.current) {
      open.current = null;
      await api.abortReceiver().catch(() => undefined);
      dispatch({ type: 'sessionEnded' });
    }
    go('#/settings');
  });

  const props = { s, dispatch, on, busy, now };
  return (
    <>
      <header class="wz-top surface"><div class="wz-top__inner">
        <a class="wordmark" href="#/">HomeStage</a>
        {s.step === 'done' ? null : mode === 'first'
          ? <button class="wz-top__exit link-btn" type="button" onClick={leave}>Set up later</button>
          : <Button small label="Cancel" disabled={busy} onClick={leave} />}
      </div></header>
      <main class="wz">
        {s.managed ? <Managed /> : (
          s.step === 'find' ? <FindStep {...props} />
            : s.step === 'pair' ? <PairStep {...props} />
              : s.step === 'network' ? <NetworkStep {...props} />
                : s.step === 'test' ? <TestStep {...props} />
                  : <DoneStep s={s} />
        )}
      </main>
    </>
  );
}

const Managed = () => (
  <section class="wz-card surface" aria-labelledby="wz-h">
    <div class="wz-head"><h1 id="wz-h">Managed by your config file</h1>
      <p>This director’s receiver is set in its config file, so it can’t be changed here. Edit the config and restart the director.</p></div>
    <div class="wz-actions"><span class="wz-note">{Icon.lock()}<span>Receiver settings are read-only.</span></span>
      <a class="btn btn--primary" href="#/settings">Settings</a></div>
  </section>
);

type Dispatch = (a: WizardAction) => void;

/** Runs a discovery while the Find step is scanning. */
function useScan(api: Api, scanning: boolean, dispatch: Dispatch) {
  useEffect(() => {
    if (!scanning) return undefined;
    let live = true;
    api.discoverReceivers().then(
      (receivers) => live && dispatch({ type: 'scanned', receivers }),
      (e: unknown) => {
        if (!live) return;
        dispatch({ type: 'scanned', receivers: [] });
        dispatch({ type: 'failed', code: codeOf(e) });
      },
    );
    return () => {
      live = false;
    };
  }, [api, scanning, dispatch]);
}

/** Re-pair: look for the receiver at its known address before falling back to Find. */
function useRepairCheck(api: Api, ip: string | null, dispatch: Dispatch) {
  useEffect(() => {
    if (ip === null) return undefined;
    let live = true;
    api.scanReceiver(ip).then(
      (found) => live && dispatch(found ? { type: 'repairFound', found } : { type: 'repairMissing' }),
      () => live && dispatch({ type: 'repairMissing' }),
    );
    return () => {
      live = false;
    };
  }, [api, ip, dispatch]);
}

interface TestRun {
  readonly sessionId: string | null;
  readonly bindIp: string | null;
}

/** Plays the test card whenever the Test step is (re)starting. */
function useTestRun(api: Api, run: TestRun | null, dispatch: Dispatch) {
  const sessionId = run?.sessionId ?? null;
  const bindIp = run?.bindIp ?? null;
  const starting = run !== null;
  useEffect(() => {
    if (!starting) return undefined;
    if (!sessionId || !bindIp) {
      dispatch({ type: 'failed', code: 'no_session' });
      return undefined;
    }
    let live = true;
    api.testReceiver(sessionId, bindIp).then(
      (t) => live && dispatch({ type: 'testStarted', seconds: t.seconds, at: Date.now() }),
      (e: unknown) => live && dispatch({ type: 'failed', code: codeOf(e) }),
    );
    return () => {
      live = false;
    };
  }, [api, starting, sessionId, bindIp, dispatch]);
}
