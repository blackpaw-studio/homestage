// "Add a calendar": the three kinds, as a menu. Styling over calendarSourcesForm.ts, so a TDD exception.
import { useEffect, useRef, useState } from 'preact/hooks';
import { Icon } from './ui';

export type CalendarKind = 'ha' | 'ics' | 'caldav';

export function AddCalendar({ haConfigured, onAdd }: { readonly haConfigured: boolean; readonly onAdd: (kind: CalendarKind) => void }) {
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const kinds: ReadonlyArray<readonly [CalendarKind, string, string]> = [
    ['ha', 'Home Assistant', haConfigured ? 'One of its calendar entities' : 'Home Assistant isn’t configured'],
    ['ics', 'Link', 'ICS or webcal, like Google’s secret iCal address'],
    ['caldav', 'CalDAV account', 'iCloud, Fastmail or another server'],
  ];

  useEffect(() => {
    if (!open) return;
    wrap.current?.querySelector<HTMLButtonElement>('.menu__item:not([disabled])')?.focus();
    const outside = (e: PointerEvent) => {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);

  const onKeyDown = (e: KeyboardEvent) => {
    const items = [...(wrap.current?.querySelectorAll<HTMLButtonElement>('.menu__item:not([disabled])') ?? [])];
    const at = items.indexOf(document.activeElement as HTMLButtonElement);
    if (e.key === 'Escape') {
      e.preventDefault();
      setOpen(false);
      button.current?.focus();
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      items[(at + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length]?.focus();
    }
  };

  return (
    <div class="menu-wrap" ref={wrap} onKeyDown={onKeyDown}>
      <button ref={button} class="btn btn--small" type="button" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}>
        {Icon.plus()}Add a calendar<span class="caret">{Icon.caret()}</span>
      </button>
      {open ? (
        <div class="menu" role="menu" aria-label="Add a calendar">
          {kinds.map(([kind, label, hint]) => (
            <button key={kind} class="menu__item" role="menuitem" type="button" disabled={kind === 'ha' && !haConfigured}
              onClick={() => {
                setOpen(false);
                onAdd(kind);
              }}>
              <span>{label}<small>{hint}</small></span>
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}
