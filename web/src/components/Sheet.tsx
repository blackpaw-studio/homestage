// A modal sheet: slides up from the bottom on a narrow screen, a centred panel on a wide one. Generic; the gallery is
// its first user. Focus stays inside while it is open and returns to the opener on close; Esc and a press on the
// backdrop close it. The rest of the app (the sheet's siblings) is made inert and the page can't scroll behind it.
import type { ComponentChildren } from 'preact';
import { useId, useLayoutEffect, useRef } from 'preact/hooks';
import { nextFocusIndex } from '../sheetFocus';
import { Icon } from './ui';

const FOCUSABLE = 'a[href], button, input, select, textarea, summary, [tabindex]';

export interface SheetProps {
  readonly open: boolean;
  readonly title: string;
  readonly onClose: () => void;
  readonly children: ComponentChildren;
  /** Something is saving: announced to assistive tech. Closing stays allowed. */
  readonly busy?: boolean;
  /** Where focus goes on close when the opener has left the page (a page that remounts behind the sheet). */
  readonly returnTo?: string;
  /** Shows a back arrow before the title (a sheet with pages): it returns to the page before. */
  readonly onBack?: () => void;
}

const focusablesIn = (panel: HTMLElement): HTMLElement[] =>
  [...panel.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((el) =>
    !el.hasAttribute('disabled') && el.tabIndex >= 0 && el.getClientRects().length > 0);

export function Sheet({ open, title, onClose, children, busy = false, returnTo, onBack }: SheetProps) {
  const titleId = useId();
  const root = useRef<HTMLDivElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const backdrop = useRef<HTMLDivElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const pressedBackdrop = useRef(false);
  // The latest onClose without re-running the open/close effect (parents pass a fresh closure each render).
  const close = useRef(onClose);
  close.current = onClose;
  const fallback = useRef(returnTo);
  fallback.current = returnTo;

  // Layout, not passive: focus must be inside before the first keypress after the sheet appears.
  useLayoutEffect(() => {
    const host = root.current;
    const dialog = panel.current;
    if (!open || !host || !dialog) return;
    // Nothing focused (a deep link opens it) leaves no opener: focus then goes to <main>, not back to <body>.
    const active = document.activeElement;
    const opener = active instanceof HTMLElement && active !== document.body ? active : null;

    const behind = [...(host.parentElement?.children ?? [])].filter((el): el is HTMLElement => el !== host && el instanceof HTMLElement);
    const wasInert = behind.map((el) => el.inert);
    behind.forEach((el) => { el.inert = true; });
    const scroll = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    const body = dialog.querySelector<HTMLElement>('.sheet__body');
    const first = body ? focusablesIn(body)[0] : undefined;
    (first ?? closeButton.current)?.focus();

    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        close.current();
      } else if (e.key === 'Tab') {
        const items = focusablesIn(dialog);
        const next = nextFocusIndex(items.length, items.indexOf(document.activeElement as HTMLElement), e.shiftKey);
        e.preventDefault();
        (items[next] ?? dialog).focus();
      }
    };
    document.addEventListener('keydown', onKey, true);

    return () => {
      document.removeEventListener('keydown', onKey, true);
      behind.forEach((el, i) => { el.inert = wasInert[i] ?? false; });
      document.body.style.overflow = scroll;
      const gone = opener !== null && !opener.isConnected;
      const moved = gone && fallback.current ? document.querySelector<HTMLElement>(fallback.current) : null;
      (opener?.isConnected ? opener : moved ?? document.querySelector<HTMLElement>('main'))?.focus();
    };
  }, [open]);

  if (!open) return null;
  return (
    <div class="sheet-root" ref={root}
      onPointerDown={(e) => { pressedBackdrop.current = e.target === backdrop.current; }}
      onPointerUp={(e) => {
        if (pressedBackdrop.current && e.target === backdrop.current) close.current();
        pressedBackdrop.current = false;
      }}>
      <div class="sheet-backdrop" ref={backdrop} />
      <div class="sheet" ref={panel} role="dialog" aria-modal="true" aria-labelledby={titleId} aria-busy={busy || undefined} tabIndex={-1}>
        <header class="sheet__head">
          {onBack ? <button class="icon-btn" type="button" aria-label="Back" onClick={onBack}>{Icon.back()}</button> : null}
          <h2 id={titleId}>{title}</h2>
          <button class="icon-btn" type="button" aria-label="Close" ref={closeButton} onClick={() => close.current()}>{Icon.x()}</button>
        </header>
        <div class="sheet__body">{children}</div>
      </div>
    </div>
  );
}
