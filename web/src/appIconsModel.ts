// Settings › App icons: the words and checks the group and the storefront field use. Pure, so the
// rules live here and the components stay styling.
import type { AppIconSource } from './api';

/** The director's upload cap (director/app_icons/uploads.py MAX_UPLOAD_BYTES). */
export const MAX_ICON_BYTES = 1024 * 1024;
const STOREFRONT = /^[a-z]{2}$/;

export const sourceLabel = (source: AppIconSource): string =>
  source === 'upload' ? 'Uploaded' : source === 'itunes' ? 'App Store' : 'No icon yet · the card shows a monogram';

const isAlnum = (ch: string): boolean => /^[\p{L}\p{N}]$/u.test(ch);

/** The card's monogram letter (director/card/np_icon.py): the name's first letter or digit, else
 * the bundle id's last part's, else "?". */
export function monogramGlyph(name: string | null, bundleId: string): string {
  const last = bundleId.split('.').pop() ?? '';
  const ch = [...(name ?? ''), ...last].find(isAlnum);
  return ch ? ch.toUpperCase() : '?';
}

export const storefrontError = (value: string): string | null =>
  STOREFRONT.test(value) ? null : 'Use a two-letter country code, like us or gb.';

/** A check before sending: the director decides the type from the bytes. */
export function tooLargeError(size: number): string | null {
  if (size <= 0) return 'That file is empty.';
  return size > MAX_ICON_BYTES ? 'That file is over 1 MB. Use a smaller PNG or JPEG.' : null;
}
