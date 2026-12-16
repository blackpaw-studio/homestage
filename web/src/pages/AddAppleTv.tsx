// #/apple-tvs/add (and …/repair, …/app-list): Add Apple TV in the wizard's focused shell. This page
// owns the API calls and feeds their results to the pure reducer in addAtvModel.ts; the step views
// are in components/AddAtvSteps.tsx.
import { useEffect, useReducer, useRef, useState } from 'preact/hooks';
import { ApiError, type Api, type AppleTv } from '../api';
import { initAdd, reduce, type AddAction, type AddMode } from '../addAtvModel';
import { Code1Step, Code2Step, DoneStep, FindStep, PairStep, type AddHandlers } from '../components/AddAtvSteps';
import { Button } from '../components/ui';
import { PIN_LENGTH, SESSION_TTL_MS } from '../setupModel';

const TICK_MS = 250;
const IPV4 = /^(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)$/;

export interface AddAppleTvProps {
  readonly api: Api;
  readonly mode: AddMode;
  /** The saved Apple TV to re-pair or give its app list; null to add one. */
  readonly saved: AppleTv | null;
  /** The receiver's pairing name, which the Apple TV lists the pairing under. */
  readonly clientName: string;
  readonly go: (hash: string) => void;
  /** After a commit: reload the Apple TV list so the rest of the app sees it. */
  readonly onChanged: () => Promise<void>;
  /** The current list, for Done's playing line. */
  readonly devices: readonly AppleTv[];
}

const codeOf = (e: unknown): string => (e instanceof ApiError && e.code ? e.code : 'error');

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

type Dispatch = (a: AddAction) => void;

/** Runs a discovery while Find is scanning. */
function useScan(api: Api, scanning: boolean, dispatch: Dispatch) {
  useEffect(() => {
    if (!scanning) return undefined;
    let live = true;
    api.discoverAppleTvs().then(
      (apple_tvs) => live && dispatch({ type: 'scanned', apple_tvs }),
      (e: unknown) => {
        if (!live) return;
        dispatch({ type: 'scanned', apple_tvs: [] });
        dispatch({ type: 'failed', code: codeOf(e) });
      },
    );
    return () => {
      live = false;
    };
  }, [api, scanning, dispatch]);
}

/** Loads the app count once Done has the app list paired. Right after pairing the director is
 * still connecting, so a failed load tries again once the Apple TV shows as connected. */
function useAppCount(api: Api, deviceId: string | null, connected: boolean): number | null {
  const [count, setCount] = useState<number | null>(null);
  const have = count !== null;
  useEffect(() => {
    if (!deviceId || have) return undefined;
    let live = true;
    // Without a count Done says "its apps"; the next connect retries.
    api.appleTvApps(deviceId).then((apps) => live && setCount(apps.length), () => undefined);
    return () => {
      live = false;
    };
  }, [api, deviceId, connected, have]);
  return count;
}

export function AddAppleTv({ api, mode, saved, clientName, go, onChanged, devices }: AddAppleTvProps) {
  const [s, dispatch] = useReducer(reduce, undefined, () => initAdd(mode, saved));
  const [busy, setBusy] = useState(false);
  const ipTokens = useRef(0);
  const act = async (fn: () => Promise<void>) => {
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      dispatch({ type: 'failed', code: codeOf(e) });
    } finally {
      setBusy(false);
    }
  };

  // Leaving mid-session ends it now rather than when it times out, so the other flow isn't busy.
  const open = useRef<string | null>(null);
  open.current = s.step === 'done' ? null : s.sessionId;
  useEffect(() => () => {
    if (open.current) void api.atvPairCancel().catch(() => undefined);
  }, [api]);

  useScan(api, s.step === 'find' && s.find === 'scanning', dispatch);

  const target = s.target?.device ?? null;
  const showCode = (protocol: 'airplay' | 'companion') => act(async () => {
    if (!target) return;
    const sessionId = await api.atvPairStart(target, protocol, s.sessionId ?? undefined);
    dispatch({ type: 'codeShown', sessionId, at: Date.now() });
  });

  // Code 2 asks for its own code as soon as it opens (after Code 1, or Pair app list alone).
  const askCode2 = s.step === 'code2' && s.code === 'starting' && !busy;
  useEffect(() => {
    if (askCode2) void showCode('companion');
  }, [askCode2]); // once per opening: a failure moves Code 2 to 'ready', which waits for Show code

  const coding = (s.step === 'code1' || s.step === 'code2') && s.code === 'pin';
  const now = useTicker(coding);
  useEffect(() => {
    if (coding && s.codeShownAt !== null && now >= s.codeShownAt + SESSION_TTL_MS) dispatch({ type: 'failed', code: 'expired' });
  }, [now, coding, s.codeShownAt]);

  const finished = s.step === 'done';
  useEffect(() => {
    if (finished) void onChanged();
  }, [finished, onChanged]);

  const on: AddHandlers = {
    rescan: () => dispatch({ type: 'scanStarted' }),
    checkIp: async () => {
      if (s.ipCheck !== null) return; // one check at a time
      const ip = s.ipText.trim();
      if (!IPV4.test(ip)) return dispatch({ type: 'failed', code: 'bad_ip' });
      const token = ++ipTokens.current;
      dispatch({ type: 'ipCheckStarted', token });
      try {
        dispatch({ type: 'ipChecked', token, ip, found: await api.scanAppleTv(ip) });
      } catch (e) {
        dispatch({ type: 'ipCheckFailed', token, code: codeOf(e) });
      }
    },
    showCode: () => void showCode(s.step === 'code2' ? 'companion' : 'airplay'),
    finish: () => act(async () => {
      if (!s.sessionId || s.pin.length !== PIN_LENGTH) return;
      dispatch({ type: 'finished', result: await api.atvPairFinish(s.sessionId, s.pin) });
    }),
    skip: () => act(async () => {
      if (!s.sessionId) return;
      dispatch({ type: 'finished', result: await api.atvPairSkip(s.sessionId), skipped: true });
    }),
    back: () => act(async () => {
      // Leaving a code ends the session: the Apple TV stops showing it, and nothing was saved.
      if ((s.step === 'code1' || s.step === 'code2') && s.sessionId) await api.atvPairCancel();
      dispatch({ type: 'back' });
    }),
  };

  const leave = () => act(async () => {
    if (open.current) {
      open.current = null;
      await api.atvPairCancel().catch(() => undefined);
    }
    go('#/settings');
  });

  const props = { s, dispatch, on, busy, now, clientName };
  const atv = devices.find((d) => d.id === s.deviceId) ?? null;
  return (
    <>
      <header class="wz-top surface"><div class="wz-top__inner">
        <a class="wordmark" href="#/">HomeStage</a>
        {finished ? null : <Button small label="Cancel" disabled={busy} onClick={leave} />}
      </div></header>
      <main class="wz">
        {s.step === 'find' ? <FindStep {...props} />
          : s.step === 'pair' ? <PairStep {...props} />
            : s.step === 'code1' ? <Code1Step {...props} />
              : s.step === 'code2' ? <Code2Step {...props} />
                : <DoneView api={api} s={s} atv={atv} />}
      </main>
    </>
  );
}

function DoneView({ api, s, atv }: { readonly api: Api; readonly s: Parameters<typeof DoneStep>[0]['s']; readonly atv: AppleTv | null }) {
  const appCount = useAppCount(api, s.appList ? s.deviceId : null, atv?.status === 'connected');
  return <DoneStep s={s} atv={atv} appCount={appCount} />;
}
