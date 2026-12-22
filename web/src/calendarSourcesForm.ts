// Settings › Calendars: ICS links and CalDAV accounts. Pure edits, the checks that mirror
// director/agenda/config.py, and the payloads. Secrets are write-only: one is sent only when typed.
import { MAX_CALENDARS } from './activitiesForm';
import type {
  CalDavCalendarSource, CalDavCheck, CalendarSource, IcsCalendar, PickedCalendar, RulesSettings,
} from './api';
import type { FieldErrors } from './formRules';
import { nativeCalendarProblem } from './staleNotice';

/** `key` identifies a new source's row until the director gives it an id; it is never sent. */
export type LinkDraft = IcsCalendar & { readonly key?: string };
export type AccountDraft = CalDavCalendarSource & { readonly key?: string };
export type SourceDraft = LinkDraft | AccountDraft;

export const CALDAV_PRESETS: readonly { readonly label: string; readonly server: string }[] = [
  { label: 'iCloud', server: 'https://caldav.icloud.com' },
  { label: 'Fastmail', server: 'https://caldav.fastmail.com' },
  { label: 'Other', server: '' },
];

const LINK_URL = /^(https?|webcal):\/\/[^\s/]+\S*$/i;
const SERVER_URL = /^https:\/\/[^\s@/]+(\/\S*)?$/i;

let drafted = 0;
const newKey = (): string => `new-${(drafted += 1)}`;

export const newLink = (): LinkDraft => ({ id: null, key: newKey(), kind: 'ics', name: '', url: '' });
export const newAccount = (server: string): AccountDraft =>
  ({ id: null, key: newKey(), kind: 'caldav', name: '', server, username: '', password: '', calendars: [] });

export const sourcesDraft = (settings: Pick<RulesSettings, 'calendar_sources'>): readonly SourceDraft[] => settings.calendar_sources ?? [];

export const addSource = (list: readonly SourceDraft[], source: SourceDraft): readonly SourceDraft[] => [...list, source];
export const removeSource = (list: readonly SourceDraft[], index: number): readonly SourceDraft[] => list.filter((_, i) => i !== index);
export const replaceSource = (list: readonly SourceDraft[], index: number, source: SourceDraft): readonly SourceDraft[] =>
  list.map((s, i) => (i === index ? source : s));

/** What the one limit counts: Home Assistant entities, links and ticked CalDAV calendars. */
export const calendarCount = (haCalendars: number, sources: readonly CalendarSource[]): number =>
  sources.reduce((n, s) => n + (s.kind === 'caldav' ? s.calendars.length : 1), haCalendars);

export function hostOfAddress(address: string): string {
  try {
    return new URL(address).hostname;
  } catch {
    return '';
  }
}

export const accountLabel = (a: AccountDraft): string =>
  a.name.trim() || CALDAV_PRESETS.find((p) => p.server === a.server)?.label || hostOfAddress(a.server) || 'CalDAV account';

/** A saved link reads as its host and name; the link itself is never shown. */
export const linkLabel = (l: LinkDraft): string => [l.host, l.name.trim()].filter(Boolean).join(' · ') || 'New link';

// ---- the password -----------------------------------------------------------------------------

const savedAccount = (draft: AccountDraft, original: readonly SourceDraft[]): AccountDraft | undefined =>
  draft.id === null ? undefined : original.find((s): s is AccountDraft => s.kind === 'caldav' && s.id === draft.id);

const sameLogin = (a: AccountDraft, b: AccountDraft): boolean =>
  a.server.trim() === b.server.trim() && a.username.trim() === b.username.trim();

/** A stored password never follows to another server or username. */
export function passwordRequired(draft: AccountDraft, original: readonly SourceDraft[]): boolean {
  const saved = savedAccount(draft, original);
  return !saved || !sameLogin(saved, draft);
}

/** An edit to an account. Picks belong to one login: another server or username drops them, the saved one restores them. */
export function editAccount(draft: AccountDraft, patch: Partial<AccountDraft>, original: readonly SourceDraft[]): AccountDraft {
  const next = { ...draft, ...patch };
  if (sameLogin(draft, next)) return next;
  const saved = savedAccount(next, original);
  return { ...next, calendars: saved && sameLogin(saved, next) ? saved.calendars : [] };
}

export const canCheck = (draft: AccountDraft, original: readonly SourceDraft[]): boolean =>
  SERVER_URL.test(draft.server.trim()) && draft.username.trim() !== ''
  && (Boolean(draft.password) || !passwordRequired(draft, original));

export function checkRequest(draft: AccountDraft, original: readonly SourceDraft[]): CalDavCheck {
  const reusable = !passwordRequired(draft, original) && draft.id !== null;
  return {
    server: draft.server.trim(), username: draft.username.trim(),
    ...(draft.password ? { password: draft.password } : {}),
    ...(reusable && draft.id !== null ? { source_id: draft.id } : {}),
  };
}

// ---- the tick list ----------------------------------------------------------------------------

/** The picks the server still offers, under its current names; ids stay. */
export const pickFound = (picked: readonly PickedCalendar[], found: readonly PickedCalendar[]): readonly PickedCalendar[] =>
  picked.flatMap((p) => {
    const now = found.find((f) => f.url === p.url);
    return now ? [{ ...p, name: now.name, color: now.color }] : [];
  });

export const toggleCalendar = (picked: readonly PickedCalendar[], calendar: PickedCalendar): readonly PickedCalendar[] =>
  picked.some((p) => p.url === calendar.url) ? picked.filter((p) => p.url !== calendar.url) : [...picked, calendar];

// ---- checks and payload -----------------------------------------------------------------------

/** Keys are the server's: `calendar_sources.<i>.<field>`, and `calendar_sources` for the shared limit. */
export function validateSources(drafts: readonly SourceDraft[], original: readonly SourceDraft[], haCalendars: number): FieldErrors {
  const out: Record<string, string> = {};
  if (calendarCount(haCalendars, drafts) > MAX_CALENDARS) out.calendar_sources = `Up to ${MAX_CALENDARS} calendars.`;
  drafts.forEach((s, i) => {
    const at = (field: string, message: string) => { out[`calendar_sources.${i}.${field}`] = message; };
    if (s.kind === 'ics') {
      if (s.url === undefined && s.id !== null) return; // the saved link stays
      if (!s.url?.trim()) at('url', 'Paste the calendar link.');
      else if (!LINK_URL.test(s.url.trim())) at('url', 'Use an https://, http:// or webcal:// link.');
      return;
    }
    if (!SERVER_URL.test(s.server.trim())) at('server', 'Enter the server’s https:// address.');
    if (!s.username.trim()) at('username', 'Enter the username.');
    if (!s.password) {
      const saved = savedAccount(s, original);
      if (saved && !sameLogin(saved, s)) at('password', 'Type the password again: the server or username changed.');
      else if (!saved || s.password === '') at('password', 'Enter the password.');
    }
    if (s.calendars.length === 0) at('calendars', 'Check the account, then tick at least one calendar.');
  });
  return out;
}

const toPayload = (s: SourceDraft): CalendarSource => {
  const id = s.id === null ? {} : { id: s.id };
  if (s.kind === 'ics') {
    const url = s.url?.trim();
    return { ...id, kind: s.kind, name: s.name.trim(), ...(url ? { url } : {}) } as CalendarSource;
  }
  return {
    ...id, kind: s.kind, name: s.name.trim(), server: s.server.trim(), username: s.username.trim(),
    ...(s.password ? { password: s.password } : {}), calendars: s.calendars,
  } as CalendarSource; // a new source has no id yet; the director assigns it
};

/** What to put in the settings' `calendar_sources`: undefined leaves them as saved. */
export const toSourcesPayload = (drafts: readonly SourceDraft[], original: readonly SourceDraft[]): readonly CalendarSource[] | undefined =>
  JSON.stringify(drafts) === JSON.stringify(original) ? undefined : drafts.map(toPayload);

// ---- errors -----------------------------------------------------------------------------------

export interface SourceErrors {
  /** One line for the source's own row. */
  readonly account: string | null;
  /** By calendar id, when they differ. */
  readonly calendars: Readonly<Record<string, string>>;
}

/** The director's per-calendar reasons for one source; an account failing as a whole says so once. */
export function sourceErrorText(source: SourceDraft, errors: Readonly<Record<string, string>>): SourceErrors {
  if (source.kind === 'ics') {
    const reason = source.id === null ? undefined : errors[source.id];
    return { account: reason ? nativeCalendarProblem(reason, 'ics') : null, calendars: {} };
  }
  const failed = source.calendars.flatMap((c) => {
    const reason = errors[`${source.id}/${c.id}`];
    return c.id && reason ? [[c.id, reason] as const] : [];
  });
  const first = failed[0]?.[1];
  if (first && failed.length === source.calendars.length && failed.every(([, r]) => r === first)) {
    return { account: nativeCalendarProblem(first, 'caldav'), calendars: {} };
  }
  return { account: null, calendars: Object.fromEntries(failed.map(([id, r]) => [id, nativeCalendarProblem(r, 'caldav')])) };
}
