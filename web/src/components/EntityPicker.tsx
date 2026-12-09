// Home Assistant entity picker: a button showing the pick, which opens
// a search combobox over /api/ha/entities. Without Home Assistant an entity ID can still be typed.
import type { ComponentChildren } from 'preact';
import { useEffect, useId, useRef, useState } from 'preact/hooks';
import type { Api, HaEntity } from '../api';
import { searchDomains } from '../entitySearch';
import { Icon } from './ui';

const SEARCH_DELAY_MS = 150;
const ENTITY_ID = /^[a-z0-9_]+\.[a-z0-9_]+$/;

export interface EntityPickerProps {
  readonly api: Api;
  readonly entity: HaEntity | null;
  readonly entityId: string;
  readonly invalid: boolean;
  readonly labelledBy: string;
  readonly onPick: (entity: HaEntity) => void;
  /** Only these domains' entities (filtered on the server), e.g. "image" or ["image", "camera"]. */
  readonly domain?: string | readonly string[];
  /** Shown before the name on the closed button: a thumbnail or an icon tile. */
  readonly lead?: ComponentChildren;
  /** The closed button's text with nothing picked. */
  readonly placeholder?: string;
  /** Show the state chip (off for image entities, whose state is a long timestamp). */
  readonly showState?: boolean;
}

type Search = { readonly phase: 'loading' } | { readonly phase: 'ready'; readonly items: readonly HaEntity[] } | { readonly phase: 'failed' };

/** Underline the first case-insensitive match of `q`. */
function Hi({ text, q }: { readonly text: string; readonly q: string }) {
  const at = q ? text.toLowerCase().indexOf(q.toLowerCase()) : -1;
  if (at < 0) return <>{text}</>;
  return <>{text.slice(0, at)}<mark>{text.slice(at, at + q.length)}</mark>{text.slice(at + q.length)}</>;
}

export function EntityPicker({ api, entity, entityId, invalid, labelledBy, onPick, domain, lead, placeholder = 'Pick an entity', showState = true }: EntityPickerProps) {
  const domains = typeof domain === 'string' ? [domain] : domain ?? [];
  const domainKey = domains.join(',');
  const uid = useId();
  const pickedId = `${uid}-picked`;
  const listId = `${uid}-list`;
  const optionId = (i: number) => `${uid}-opt-${i}`;
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState('');
  const [search, setSearch] = useState<Search>({ phase: 'loading' });
  const [active, setActive] = useState(0);
  const wrap = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!open) return;
    const ctl = new AbortController();
    setSearch({ phase: 'loading' });
    const timer = setTimeout(() => {
      searchDomains((d) => api.haEntities(q.trim(), ctl.signal, d), domains).then(
        (items) => {
          setSearch({ phase: 'ready', items });
          setActive(0);
        },
        () => !ctl.signal.aborted && setSearch({ phase: 'failed' }),
      );
    }, SEARCH_DELAY_MS);
    return () => {
      clearTimeout(timer);
      ctl.abort();
    };
  }, [api, open, q, domainKey]);

  useEffect(() => {
    if (!open) return;
    input.current?.focus();
    const outside = (e: PointerEvent) => {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);

  const items = search.phase === 'ready' ? search.items : [];
  const close = () => {
    setOpen(false);
    setQ('');
    requestAnimationFrame(() => button.current?.focus());
  };
  const pick = (e: HaEntity) => {
    onPick(e);
    close();
  };
  const typed = q.trim();
  const inDomain = (id: string) => domains.length === 0 || domains.some((d) => id.startsWith(`${d}.`));
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      close();
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (items.length) setActive((active + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const hit = items[active];
      if (hit) pick(hit);
      else if (ENTITY_ID.test(typed) && inDomain(typed)) pick({ entity_id: typed, name: typed, state: '' });
    }
  };

  if (!open) {
    const name = entity?.name ?? (entityId || placeholder);
    return (
      <div class="combo" ref={wrap}>
        <button
          ref={button}
          class="combo__picked"
          type="button"
          aria-haspopup="listbox"
          aria-expanded="false"
          aria-labelledby={`${labelledBy} ${pickedId}`}
          aria-invalid={invalid || undefined}
          onClick={() => setOpen(true)}
        >
          {lead}
          <span class="grow" id={pickedId}>
            {name}
            {entityId ? <small class="mono secondary">{entityId}</small> : null}
          </span>
          {showState && entity?.state ? <span class="state-chip" title="State now">{entity.state}</span> : null}
          <span class="caret-ic">{Icon.caret()}</span>
        </button>
      </div>
    );
  }

  const foot = search.phase === 'loading' ? 'Searching…'
    : search.phase === 'failed' ? 'Couldn’t search Home Assistant. Type an entity ID and press Enter.'
      : items.length === 0 ? (ENTITY_ID.test(typed) && inDomain(typed) ? `No matches. Press Enter to use ${typed}.` : 'No matches.')
        : `${items.length} ${items.length === 1 ? 'match' : 'matches'} · type to search names and entity IDs`;
  return (
    <div class="combo" ref={wrap} onKeyDown={onKeyDown}>
      <div class="combo__field">
        {Icon.search()}
        <input
          ref={input}
          class="wide"
          type="search"
          role="combobox"
          aria-expanded="true"
          aria-controls={listId}
          aria-activedescendant={items[active] ? optionId(active) : undefined}
          aria-label="Search Home Assistant entities"
          autocomplete="off"
          value={q}
          onInput={(e) => setQ(e.currentTarget.value)}
        />
      </div>
      <ul class="options" id={listId} role="listbox" aria-label="Entities">
        {items.map((e, i) => (
          <li
            key={e.entity_id}
            id={optionId(i)}
            role="option"
            aria-selected={i === active}
            onPointerDown={(ev) => ev.preventDefault()}
            onClick={() => pick(e)}
          >
            <span class="grow"><b><Hi text={e.name} q={typed} /></b><span class="mono"><Hi text={e.entity_id} q={typed} /></span></span>
            {showState ? <span class="state-chip">{e.state}</span> : null}
          </li>
        ))}
        <li class="options__foot" role="presentation" aria-live="polite">{foot}</li>
      </ul>
    </div>
  );
}
