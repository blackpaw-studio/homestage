// Immediate saves for the Rules list (reorder and the enable switch).
import type { Api, Rule, RulesSettingsResponse } from './api';
import { moveDown, moveTo, moveUp } from './ruleOrder';
import { saveRulesSettings } from './saveFlow';

/** A list edit, as a pure function of the latest rules. */
export type RulesChange = (rules: readonly Rule[]) => readonly Rule[];

export type QueueFailure =
  | { readonly kind: 'conflict'; readonly latest: RulesSettingsResponse }
  | { readonly kind: 'error'; readonly message: string };

export interface QueueEvents {
  /** One change landed; `response` is the server's new settings and version. */
  readonly saved: (response: RulesSettingsResponse, done: string) => void;
  /** A save was refused or failed; nothing after it was sent. */
  readonly failed: (failure: QueueFailure) => void;
  /** Nothing left to send. */
  readonly idle: () => void;
}

export interface RulesQueue {
  readonly push: (change: RulesChange, done: string) => void;
}

/** Turn one rule on or off. */
export const setEnabled = (id: string, enabled: boolean): RulesChange => (rules) =>
  rules.map((r) => (r.id === id ? { ...r, enabled } : r));

/** Move one rule a place up or down, wherever it is by then. */
export const moveRule = (id: string, dir: 'up' | 'down'): RulesChange => (rules) => {
  const at = rules.findIndex((r) => r.id === id);
  if (at < 0) return rules;
  return dir === 'up' ? moveUp(rules, at) : moveDown(rules, at);
};

/** Move one rule to a position (a drop). */
export const moveRuleTo = (id: string, to: number): RulesChange => (rules) => {
  const at = rules.findIndex((r) => r.id === id);
  return at < 0 ? rules : moveTo(rules, at, to);
};

const messageOf = (e: unknown) => (e instanceof Error ? e.message : String(e));

/**
 * Changes queue and go one at a time. A run starts from the latest settings; each later change is
 * applied to, and sent against the version of, the settings the previous save returned. A failure
 * ends the run and drops what was queued behind it, since those edits assumed it landed.
 */
export function createRulesQueue(api: Api, latest: () => RulesSettingsResponse, events: QueueEvents): RulesQueue {
  const queued: Array<{ readonly change: RulesChange; readonly done: string }> = [];
  let running = false;

  const run = async () => {
    running = true;
    let base = latest();
    try {
      for (let next = queued.shift(); next; next = queued.shift()) {
        const out = await saveRulesSettings(api, base, { ...base.settings, rules: next.change(base.settings.rules) });
        if (out.kind !== 'saved') {
          queued.length = 0;
          events.failed(out.kind === 'conflict' ? { kind: 'conflict', latest: out.latest }
            : { kind: 'error', message: out.kind === 'invalid' ? Object.values(out.fields).join(' ') : 'A source is in use.' });
          break;
        }
        base = out.response;
        events.saved(out.response, next.done);
      }
    } catch (e) {
      queued.length = 0;
      events.failed({ kind: 'error', message: messageOf(e) });
    } finally {
      running = false;
      events.idle();
    }
  };

  return {
    push: (change, done) => {
      queued.push({ change, done });
      if (!running) void run();
    },
  };
}
