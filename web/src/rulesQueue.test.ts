import { describe, expect, it } from 'vitest';
import { InvalidSettingsError, StaleSettingsError, type Api, type Rule, type RulesSettings, type RulesSettingsResponse } from './api';
import { createRulesQueue, moveRule, moveRuleTo, setEnabled, type QueueFailure, type RulesChange } from './rulesQueue';

const rule = (id: string): Rule => ({
  id, name: id, enabled: true, source_id: 'cam', active_hours: null,
  trigger: { type: 'schedule', days: ['mon'], start: '18:00', end: '19:00' },
});
const response = (version: number, rules: readonly Rule[]): RulesSettingsResponse =>
  ({ settings_version: version, settings: { enabled: true, retry_count: 3, sources: [], rules } }) as unknown as RulesSettingsResponse;

const toggle = (id: string, enabled: boolean): RulesChange => (rules) => rules.map((r) => (r.id === id ? { ...r, enabled } : r));
const reverse: RulesChange = (rules) => [...rules].reverse();

/** A server whose PUTs answer only when the test says, so saves can overlap. */
function slowServer(start: RulesSettingsResponse) {
  const puts: Array<{ version: number; rules: readonly Rule[]; answer: (err?: Error) => void }> = [];
  let version = start.settings_version;
  const api = {
    putRulesSettings: (v: number, settings: RulesSettings) => new Promise<RulesSettingsResponse>((resolve, reject) => {
      puts.push({
        version: v,
        rules: settings.rules,
        answer: (err) => {
          if (err) return reject(err);
          version += 1;
          resolve(response(version, settings.rules));
        },
      });
    }),
  } as unknown as Api;
  return { api, puts };
}

const tick = () => new Promise((r) => setTimeout(r, 0));

function harness(start: RulesSettingsResponse) {
  const server = slowServer(start);
  let latest = start;
  const log: string[] = [];
  const failures: QueueFailure[] = [];
  const queue = createRulesQueue(server.api, () => latest, {
    saved: (r, done) => {
      latest = r;
      log.push(`saved v${r.settings_version}: ${done}`);
    },
    failed: (f) => failures.push(f),
    idle: () => log.push('idle'),
  });
  return { ...server, queue, log, failures };
}

describe('createRulesQueue', () => {
  it('sends back-to-back changes in order, each against the version the previous save returned', async () => {
    const h = harness(response(4, [rule('a'), rule('b')]));
    h.queue.push(toggle('a', false), 'a off');
    h.queue.push(reverse, 'reversed');
    await tick();
    expect(h.puts).toHaveLength(1);
    h.puts[0]?.answer();
    await tick();
    expect(h.puts).toHaveLength(2);
    expect(h.puts.map((p) => p.version)).toEqual([4, 5]);
    // The second change applies on top of the first, not on the stale list.
    expect(h.puts[1]?.rules.map((r) => [r.id, r.enabled])).toEqual([['b', true], ['a', false]]);
    h.puts[1]?.answer();
    await tick();
    expect(h.log).toEqual(['saved v5: a off', 'saved v6: reversed', 'idle']);
  });

  it('stops at a failed save, reports it, and never sends what was queued behind it', async () => {
    const h = harness(response(4, [rule('a'), rule('b')]));
    h.queue.push(toggle('a', false), 'a off');
    h.queue.push(reverse, 'reversed');
    await tick();
    h.puts[0]?.answer(new InvalidSettingsError({ 'rules.0.name': 'Too long.' }));
    await tick();
    expect(h.puts).toHaveLength(1);
    expect(h.failures).toEqual([{ kind: 'error', message: 'Too long.' }]);
    expect(h.log).toEqual(['idle']);
  });

  it('hands back the latest settings on a conflict', async () => {
    const h = harness(response(4, [rule('a')]));
    const latest = response(9, [rule('z')]);
    h.queue.push(toggle('a', false), 'a off');
    await tick();
    h.puts[0]?.answer(new StaleSettingsError(latest));
    await tick();
    expect(h.failures).toEqual([{ kind: 'conflict', latest }]);
  });

  it('a change queued after the queue drained starts a new run from the latest version', async () => {
    const h = harness(response(4, [rule('a')]));
    h.queue.push(toggle('a', false), 'a off');
    await tick();
    h.puts[0]?.answer();
    await tick();
    h.queue.push(toggle('a', true), 'a on');
    await tick();
    expect(h.puts.map((p) => p.version)).toEqual([4, 5]);
  });
});

describe('change builders', () => {
  const ids = (rules: readonly Rule[]) => rules.map((r) => r.id);
  it('find their rule by id, so they still apply after an earlier change moved it', () => {
    const list = [rule('a'), rule('b'), rule('c')];
    expect(ids(moveRule('c', 'down')(reverse(list)))).toEqual(['b', 'c', 'a']);
    expect(ids(moveRuleTo('a', 0)(list))).toEqual(['a', 'b', 'c']);
    expect(ids(moveRuleTo('a', 2)(list))).toEqual(['b', 'c', 'a']);
    expect(setEnabled('b', false)(list).map((r) => r.enabled)).toEqual([true, false, true]);
  });

  it('leave the list alone when the rule is gone', () => {
    const list = [rule('a')];
    expect(moveRule('x', 'down')(list)).toBe(list);
    expect(moveRuleTo('x', 0)(list)).toBe(list);
  });
});
