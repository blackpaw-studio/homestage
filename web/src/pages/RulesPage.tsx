// Rules in priority order. Reorder and the enable switch save at once; there is no save bar.
import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import type { HaEntity, Rule, RulesSettingsResponse } from '../api';
import { useTeamNames } from '../hooks';
import { Icon, Notice } from '../components/ui';
import { GalleryButton, ListHead, RouteLine, Tile } from '../components/v3';
import { MAX_RULES, isRotate } from '../ruleForm';
import { ruleStatusLine } from '../ruleStatus';
import { AGENDA_TODAY } from '../activitiesForm';
import { hoursText, triggerSummary } from '../ruleText';
import { createRulesQueue, moveRule, moveRuleTo, setEnabled, type RulesChange } from '../rulesQueue';
import type { PageCommon } from './common';

export interface RulesPageProps extends PageCommon {
  readonly loaded: RulesSettingsResponse;
  readonly entities: Readonly<Record<string, HaEntity>>;
  readonly onSaved: (next: RulesSettingsResponse) => void;
  readonly reload: () => Promise<void>;
  readonly openGallery: () => void;
}

type Banner = { readonly kind: 'conflict' } | { readonly kind: 'error'; readonly message: string } | null;
interface Drag { readonly from: number; readonly over: number | null }

const nameOf = (r: Rule | undefined) => r?.name ?? 'This rule';

export function RulesPage({ api, status, now, loaded, entities, onSaved, openGallery }: RulesPageProps) {
  // What the list shows: the saved rules with every queued change applied on top, so controls
  // move at once. A change leaves `pending` when its save lands; a failure clears the rest.
  const teamNames = useTeamNames(api, loaded.settings.rules);
  const [pending, setPending] = useState<readonly RulesChange[]>([]);
  const [banner, setBanner] = useState<Banner>(null);
  const [footer, setFooter] = useState<string | null>(null);
  const [drag, setDrag] = useState<Drag | null>(null);
  const [armed, setArmed] = useState<string | null>(null);
  const [focusAfter, setFocusAfter] = useState<string | null>(null);
  const listRef = useRef<HTMLOListElement>(null);
  const tz = loaded.info.location.tz;
  const rules = pending.reduce<readonly Rule[]>((list, change) => change(list), loaded.settings.rules);

  // The queue outlives renders; it reads the latest props through refs.
  const latest = useRef({ loaded, onSaved });
  latest.current = { loaded, onSaved };
  const lastDone = useRef<string | null>(null);
  const queue = useMemo(() => createRulesQueue(api, () => latest.current.loaded, {
    saved: (response, done) => {
      setPending((p) => p.slice(1));
      lastDone.current = done;
      latest.current.onSaved(response);
    },
    failed: (failure) => {
      setPending([]);
      lastDone.current = null;
      if (failure.kind === 'conflict') {
        latest.current.onSaved(failure.latest);
        setBanner({ kind: 'conflict' });
      } else {
        setBanner({ kind: 'error', message: failure.message });
      }
    },
    idle: () => setFooter(lastDone.current),
  }), [api]);

  // Focus stays on the arrow you pressed; if it just became disabled, its sibling takes it.
  useEffect(() => {
    if (!focusAfter) return;
    const btn = listRef.current?.querySelector<HTMLButtonElement>(`[data-focus="${focusAfter}"]`);
    const sibling = focusAfter.endsWith(':up') ? focusAfter.replace(/:up$/, ':down') : focusAfter.replace(/:down$/, ':up');
    (btn && !btn.disabled ? btn : listRef.current?.querySelector<HTMLButtonElement>(`[data-focus="${sibling}"]`))?.focus();
    setFocusAfter(null);
  }, [focusAfter, rules]);

  /** Show the change now and queue its save; `done` is the footer line once it lands. */
  const apply = (change: RulesChange, done: (next: readonly Rule[]) => string) => {
    setPending((p) => [...p, change]);
    setBanner(null);
    queue.push(change, done(change(rules)));
  };
  const placed = (id: string, name: string) => (next: readonly Rule[]) =>
    `${name} is now rule ${next.findIndex((r) => r.id === id) + 1} of ${next.length}. Saved.`;

  const move = (index: number, dir: 'up' | 'down') => {
    const rule = rules[index];
    if (!rule?.id) return;
    setFocusAfter(`${rule.id}:${dir}`);
    apply(moveRule(rule.id, dir), placed(rule.id, rule.name));
  };
  const toggle = (index: number) => {
    const rule = rules[index];
    if (!rule?.id) return;
    apply(setEnabled(rule.id, !rule.enabled), () => `${rule.name} is ${rule.enabled ? 'off' : 'on'}. Saved.`);
  };

  // Drag: the grip arms its row as draggable; the drop line marks the slot above row `over`.
  const dropIndex = (d: Drag) => (d.over === null ? d.from : d.over > d.from ? d.over - 1 : d.over);
  const onDragOver = (index: number) => (e: DragEvent) => {
    if (!drag) return;
    e.preventDefault();
    const row = e.currentTarget as HTMLElement;
    const below = e.clientY > row.getBoundingClientRect().top + row.offsetHeight / 2;
    const over = index + (below ? 1 : 0);
    if (over !== drag.over) setDrag({ ...drag, over });
  };
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    if (!drag) return;
    const rule = rules[drag.from];
    const to = dropIndex(drag);
    setDrag(null);
    setArmed(null);
    if (rule?.id && to !== drag.from) apply(moveRuleTo(rule.id, to), placed(rule.id, rule.name));
  };
  const dragNote = (() => {
    if (!drag) return null;
    const moving = nameOf(rules[drag.from]);
    const to = dropIndex(drag);
    if (to === drag.from) return `Moving ${moving}.`;
    const target = drag.over !== null && drag.over < rules.length ? rules[drag.over] : undefined;
    return target ? `Moving ${moving}. Drop it above ${target.name} to make it rule ${to + 1}.`
      : `Moving ${moving}. Drop it at the end to make it rule ${to + 1}.`;
  })();
  const lineTop = (() => {
    if (!drag || drag.over === null || dropIndex(drag) === drag.from) return null;
    const items = listRef.current?.children;
    const item = items?.[Math.min(drag.over, rules.length - 1)] as HTMLElement | undefined;
    if (!item) return null;
    return drag.over >= rules.length ? item.offsetTop + item.offsetHeight : item.offsetTop;
  })();

  const full = rules.length >= MAX_RULES;
  const add = (
    <div class="btn-row">
      <GalleryButton onOpen={openGallery} />
      {full
        ? <span class="btn btn--primary" aria-disabled="true" title={`You’ve reached ${MAX_RULES} rules.`}>{Icon.plus()}Add rule</span>
        : <a class="btn btn--primary" href="#/rules/new">{Icon.plus()}Add rule</a>}
    </div>
  );
  const sourceName = (id: string) => loaded.settings.sources.find((s) => s.id === id)?.name ?? id;
  const haRules = rules.filter((r) => (r.trigger.type === 'ha_event' || (r.trigger.type === 'ha_state' && r.trigger.entity_id !== AGENDA_TODAY)) && r.enabled);

  return (
    <>
      <ListHead title="Rules" sub="The top rule that matches plays. When it ends, the next one that still matches takes over." action={add} />
      {banner || (status.ha === 'disconnected' && haRules.length) ? (
        <div style={{ marginBottom: 'var(--s-4)', display: 'grid', gap: 'var(--s-3)' }}>
          {banner?.kind === 'conflict' ? (
            <Notice tone="error" title="Not saved: settings changed somewhere else">
              Another tab or device saved after you opened this page. The list now shows the latest; your change wasn’t saved.
            </Notice>
          ) : null}
          {banner?.kind === 'error' ? <Notice tone="error" title="Couldn’t save that change">{banner.message}</Notice> : null}
          {status.ha === 'disconnected' && haRules.length ? (
            <Notice tone="error" title="Home Assistant is disconnected">
              Sensor rules can’t start until it reconnects. A sensor rule that’s playing ends after its hold time.
            </Notice>
          ) : null}
        </div>
      ) : null}
      {rules.length === 0 ? (
        <div class="empty surface">
          <Tile trigger="sun" />
          <h2>No rules yet</h2>
          <p>A rule says when to play which source: around sunset, on a schedule, or while a Home Assistant sensor is on. Until you add one, the HomeView only shows what you start with Play now.</p>
          <a class="btn btn--primary" href="#/rules/new">{Icon.plus()}Add rule</a>
          <button class="btn btn--small" type="button" onClick={openGallery}>or start from the gallery</button>
        </div>
      ) : (
        <section class="group" aria-labelledby="rules-label">
          <h2 class="visually-hidden" id="rules-label">Rules in priority order</h2>
          <ol class="rows rules surface" ref={listRef} onDrop={onDrop} onDragOver={(e) => drag && e.preventDefault()}>
            {lineTop !== null ? <span class="drop-line" style={{ top: `${lineTop}px` }} aria-hidden="true" /> : null}
            {rules.map((rule, i) => {
              const line = ruleStatusLine(rule, status, now, tz);
              const live = line.tone === 'live';
              const entity = rule.trigger.type === 'ha_state' || rule.trigger.type === 'ha_event' ? entities[rule.trigger.entity_id]?.name
                : rule.trigger.type === 'sports' ? teamNames[rule.trigger.team] : undefined;
              const summary = `${triggerSummary(rule.trigger, entity)}${rule.active_hours ? `, ${hoursText(rule.active_hours)}` : ''}`;
              return (
                <li
                  key={rule.id}
                  class={drag?.from === i ? 'is-drag-origin' : undefined}
                  draggable={armed === rule.id}
                  onDragStart={(e) => {
                    e.dataTransfer?.setData('text/plain', rule.id ?? '');
                    setDrag({ from: i, over: null });
                  }}
                  onDragOver={onDragOver(i)}
                  onDragEnd={() => {
                    setDrag(null);
                    setArmed(null);
                  }}
                >
                  <div class={`row rule-row${rule.enabled ? '' : ' is-off'}`}>
                    <span class="grip" aria-hidden="true" title="Drag to reorder" onPointerDown={() => setArmed(rule.id)} onPointerUp={() => !drag && setArmed(null)}>{Icon.grip()}</span>
                    <span class="rule-num" aria-hidden="true">{i + 1}</span>
                    <Tile trigger={rule.trigger.type} variant={live ? 'live' : rule.enabled ? '' : 'off'} />
                    <div class="row__body">
                      <a class="row__title" href={`#/rules/${rule.id}`}>{rule.name}{isRotate(rule) ? <> <span class="tag" title="Shares the screen with other rotating rules">Rotates</span></> : null}</a>
                      <span class="row__meta"><RouteLine route={{ lead: summary, source: sourceName(rule.source_id), trigger: null }} /></span>
                      <span class={`when${line.tone ? ` when--${line.tone}` : ''}`}>{line.text}</span>
                    </div>
                    <div class="reorder">
                      <button class="icon-btn" type="button" data-focus={`${rule.id}:up`} aria-label={`Move ${rule.name} up`} disabled={i === 0} onClick={() => move(i, 'up')}>{Icon.up()}</button>
                      <button class="icon-btn" type="button" data-focus={`${rule.id}:down`} aria-label={`Move ${rule.name} down`} disabled={i === rules.length - 1} onClick={() => move(i, 'down')}>{Icon.down()}</button>
                    </div>
                    <span class="switch">
                      <input type="checkbox" role="switch" aria-label={`${rule.name} enabled`} checked={rule.enabled} onChange={() => toggle(i)} />
                      <span />
                    </span>
                    <span class="row__chev" aria-hidden="true">{Icon.chevron()}</span>
                  </div>
                </li>
              );
            })}
          </ol>
          <div class="rows-foot group__foot">
            <span role="status" aria-live="polite">
              {dragNote ?? (pending.length ? 'Saving…' : footer ? <><span style={{ display: 'inline-flex', width: '14px', height: '14px', verticalAlign: '-2px', marginRight: '4px' }}>{Icon.check()}</span>{footer}</> : 'Drag a row, or use the arrows, to change the order. Changes save right away.')}
            </span>
            <span>{rules.length} of {MAX_RULES} rules</span>
          </div>
        </section>
      )}
    </>
  );
}
