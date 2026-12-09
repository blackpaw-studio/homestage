// Settings › App icons: the words and checks the group and the storefront field use. Pure, so the
// rules live here and the components stay styling.
import type { AppIconSource } from './api';

/** The director's upload cap (director/app_icons/uploads.py MAX_UPLOAD_BYTES). */
export const MAX_ICON_BYTES = 1024 * 1024;
const STOREFRONT = /^[a-z]{2}$/;

export const sourceLabel = (source: AppIconSource): string =>
  source === 'upload' ? 'Uploaded' : source === 'itunes' ? 'App Store' : 'No icon yet · the card shows the name alone';

export const storefrontError = (value: string): string | null =>
  STOREFRONT.test(value) ? null : 'Use a two-letter country code, like us or gb.';

/** A check before sending: the director decides the type from the bytes. */
export function tooLargeError(size: number): string | null {
  if (size <= 0) return 'That file is empty.';
  return size > MAX_ICON_BYTES ? 'That file is over 1 MB. Use a smaller PNG or JPEG.' : null;
}
