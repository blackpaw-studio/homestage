// One CalDAV account in Settings › Calendars: its row, and its form with Check and the tick list. The password is
// write-only: a saved one reads "set" until Replace. Styling over calendarSourcesForm.ts, so a TDD exception.
import type { JSX } from 'preact';
import { useEffect, useRef, useState } from 'preact/hooks';
import { ApiError, InvalidSettingsError, type Api, type PickedCalendar } from '../api';
import {
  CALDAV_PRESETS, accountLabel, canCheck, checkRequest, editAccount, passwordRequired, pickFound, sourceErrorText, toggleCalendar,
  type AccountDraft, type SourceDraft,
} from '../calendarSourcesForm';
import type { FieldErrors } from '../formRules';
import { nativeCalendarProblem } from '../staleNotice';
import { Button, Icon } from './ui';

export interface CalDavAccountProps {
  readonly api: Api;
  readonly account: AccountDraft;
  readonly original: readonly SourceDraft[];
  readonly index: number;
  readonly errors: FieldErrors;
  readonly loadErrors: Readonly<Record<string, string>>;
  /** How many more calendars the shared limit allows. */
  readonly room: number;
  readonly onChange: (account: AccountDraft) => void;
  readonly onRemove: () => void;
}

const checkProblem = (e: unknown): string => {
  if (e instanceof InvalidSettingsError) return Object.values(e.fields).join('. ') || 'Check the server, username and password.';
  if (e instanceof ApiError && e.status === 429) return 'Another check is running. Try again in a moment.';
  if (e instanceof ApiError && e.status === 502 && e.code) return nativeCalendarProblem(e.code, 'caldav');
  return e instanceof Error ? e.message : String(e);
};

const loginOf = (a: AccountDraft): string => JSON.stringify([a.server, a.username, a.password ?? '']);

export function CalDavAccount(props: CalDavAccountProps) {
  const { api, account, original, index, errors, loadErrors, room, onChange, onRemove } = props;
  const [editing, setEditing] = useState(account.id === null);
  const [found, setFound] = useState<readonly PickedCalendar[] | null>(null);
  const [checking, setChecking] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  // A check's answer applies only to the login it was asked for.
  const latest = useRef(account);
  latest.current = account;
  const login = loginOf(account);
  useEffect(() => {
    setFound(null);
    setProblem(null);
  }, [login]);

  const id = `caldav-${account.id ?? account.key}`;
  const prefix = `calendar_sources.${index}.`;
  const error = (field: string) => errors[prefix + field] ?? null;
  const pickError = Object.entries(errors).find(([k]) => k.startsWith(`${prefix}calendars`))?.[1] ?? null;
  const loaded = sourceErrorText(account, loadErrors);
  const label = accountLabel(account);
  const hasError = Object.keys(errors).some((k) => k.startsWith(prefix));
  const open = editing || hasError;
  const needsPassword = passwordRequired(account, original);
  const showPassword = needsPassword || account.password !== undefined;
  const preset = CALDAV_PRESETS.find((p) => p.server === account.server)?.label ?? 'Other';
  const update = (patch: Partial<AccountDraft>) => onChange(editAccount(account, patch, original));

  const check = async () => {
    if (checking || !canCheck(account, original)) return;
    setChecking(true);
    setProblem(null);
    try {
      const calendars = await api.checkCalDav(checkRequest(account, original));
      if (loginOf(latest.current) !== login) return;
      setFound(calendars);
      onChange({ ...latest.current, calendars: pickFound(latest.current.calendars, calendars) });
    } catch (e) {
      if (loginOf(latest.current) === login) setProblem(checkProblem(e));
    } finally {
      setChecking(false);
    }
  };
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key !== 'Enter') return;
    e.preventDefault(); // Enter checks the account; it doesn't save the page
    void check();
  };
  const field = (name: 'server' | 'username' | 'password', text: string, input: JSX.InputHTMLAttributes<HTMLInputElement>) => (
    <>
      <label class="hint hint--flush" for={`${id}-${name}`}>{text}</label>
      <input class="wide" id={`${id}-${name}`} spellcheck={false} autocapitalize="off" aria-invalid={error(name) ? true : undefined}
        aria-describedby={error(name) ? `${id}-${name}-msg` : undefined} onKeyDown={onKeyDown} {...input} />
      {error(name) ? <small class="v--error" id={`${id}-${name}-msg`}>{error(name)}</small> : null}
    </>
  );

  return (
    <li class="stack">
      <span class="label-line">
        <span class="k">
          {label}
          <small>{account.username || 'New CalDAV account'}{account.password_set && !needsPassword ? ' · password set' : ''}</small>
          {loaded.account ? <small class="v--error">{loaded.account}</small> : null}
        </span>
        <span class="cal-actions">
          {account.id !== null && !hasError ? (
            <button class="btn btn--small" type="button" aria-expanded={open} onClick={() => setEditing(!editing)}>{open ? 'Done' : 'Edit'}</button>
          ) : null}
          <button class="btn btn--icon" type="button" aria-label={`Remove ${label}`} onClick={onRemove}>{Icon.trash()}</button>
        </span>
      </span>
      {!open && account.calendars.length ? (
        <div class="cal-picks">
          {account.calendars.map((c) => (
            <span class="cal-pick" key={c.url}>
              <Swatch color={c.color} />
              <span>{c.name}{c.id && loaded.calendars[c.id] ? <small class="v--error">{loaded.calendars[c.id]}</small> : null}</span>
            </span>
          ))}
        </div>
      ) : null}
      {open ? (
        <>
          <label class="hint hint--flush" for={`${id}-preset`}>Service</label>
          <select class="select" id={`${id}-preset`} value={preset}
            onChange={(e) => update({ server: CALDAV_PRESETS.find((p) => p.label === e.currentTarget.value)?.server ?? '' })}>
            {CALDAV_PRESETS.map((p) => <option key={p.label} value={p.label}>{p.label}</option>)}
          </select>
          {field('server', 'Server', { type: 'url', value: account.server, placeholder: 'https://dav.example.com', onInput: (e) => update({ server: e.currentTarget.value }) })}
          {field('username', 'Username', { type: 'text', value: account.username, autocomplete: 'off', onInput: (e) => update({ username: e.currentTarget.value }) })}
          {showPassword ? (
            <>
              {field('password', 'App password', { type: 'password', value: account.password ?? '', autocomplete: 'new-password', onInput: (e) => update({ password: e.currentTarget.value }) })}
              {needsPassword && account.id !== null && !error('password')
                ? <span class="hint hint--flush" role="status">Type the password again: the server or username changed.</span> : null}
              {!needsPassword ? <span><Button small label="Keep saved password" onClick={() => onChange({ ...account, password: undefined })} /></span> : null}
              <span class="hint hint--flush">Use an app password made for HomeStage, not your account password.</span>
            </>
          ) : (
            <span class="label-line">
              <span class="hint hint--flush">App password: set</span>
              <Button small label="Replace" onClick={() => update({ password: '' })} />
            </span>
          )}
          <span><Button small label="Check and list calendars" busy={checking} disabled={!canCheck(account, original)} onClick={() => void check()} /></span>
          {problem ? <small class="v--error" role="alert">{problem}</small> : null}
          <Picks account={account} found={found} failed={loaded.calendars} room={room} onChange={onChange} />
          {pickError ? <small class="v--error">{pickError}</small> : null}
        </>
      ) : null}
    </li>
  );
}

function Swatch({ color }: { readonly color: string | null }) {
  return <span class="cal-swatch" aria-hidden="true" style={color ? { background: color } : undefined} />;
}

/** The server's calendars after a check, else the saved picks; unticking is always possible, ticking within the limit. */
function Picks({ account, found, failed, room, onChange }: {
  readonly account: AccountDraft;
  readonly found: readonly PickedCalendar[] | null;
  readonly failed: Readonly<Record<string, string>>;
  readonly room: number;
  readonly onChange: (account: AccountDraft) => void;
}) {
  const list = found ?? account.calendars;
  if (found && found.length === 0) return <span class="hint hint--flush" role="status">The account has no event calendars.</span>;
  if (list.length === 0) return null;
  return (
    <fieldset class="cal-picks">
      <legend class="hint hint--flush">Calendars to include</legend>
      {list.map((c) => {
        const picked = account.calendars.find((p) => p.url === c.url);
        const reason = picked?.id ? failed[picked.id] : undefined;
        return (
          <label class="cal-pick" key={c.url}>
            <input type="checkbox" checked={Boolean(picked)} disabled={!picked && room <= 0}
              onChange={() => onChange({ ...account, calendars: toggleCalendar(account.calendars, c) })} />
            <Swatch color={c.color} />
            <span>{c.name}{reason ? <small class="v--error">{reason}</small> : null}</span>
          </label>
        );
      })}
    </fieldset>
  );
}
