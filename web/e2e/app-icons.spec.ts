import { expect, test, type Locator, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { ICONS_DATA_DIR, ICONS_PORT } from '../playwright.config';

// This backend starts with Living Room Apple TV paired, having reported Example+ (in the fake App
// Store) and Example Radio (not in it). Uploads and the lookup cache start empty on every boot.
test.use({ baseURL: `http://localhost:${ICONS_PORT}` });
test.describe.configure({ mode: 'serial' });

const ICON = fs.readFileSync(path.join(import.meta.dirname, '../../tests/fixtures/np/icon-example.png'));
const SVG = Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><rect width="64" height="64"/></svg>');
const UPLOADED = path.join(ICONS_DATA_DIR, 'app-icons/uploads/com.example.radio.png');
const SETTINGS_FILE = path.join(ICONS_DATA_DIR, 'settings.json');

const row = (page: Page, bundleId: string): Locator =>
  page.getByRole('region', { name: 'App icons' }).getByRole('listitem').filter({ hasText: bundleId });
/** The <img> has decoded a real picture, not just been put in the page. */
const loaded = async (img: Locator) => expect.poll(() => img.evaluate((el: HTMLImageElement) => el.complete && el.naturalWidth)).toBeGreaterThan(0);

test.beforeEach(async ({ page }) => {
  await page.goto('/#/settings');
});

test('an app in the App Store shows its icon; one that isn’t shows the no-icon note', async ({ page }) => {
  const player = row(page, 'com.example.player');
  await expect(player).toContainText('App Store');
  await loaded(player.getByRole('img', { name: 'Example+ icon' }));
  await expect(row(page, 'com.example.radio')).toContainText('No icon yet');
});

test('an upload shows at once and is stored; Remove brings the no-icon note back', async ({ page }) => {
  const radio = row(page, 'com.example.radio');
  await radio.getByLabel('Upload the icon for Example Radio').setInputFiles({ name: 'radio.png', mimeType: 'image/png', buffer: ICON });
  await expect(radio).toContainText('Uploaded');
  await loaded(radio.getByRole('img', { name: 'Example Radio icon' }));
  expect(fs.existsSync(UPLOADED)).toBe(true);

  await radio.getByRole('button', { name: 'Remove' }).click();
  await expect(radio).toContainText('No icon yet');
  await expect(radio.getByRole('img')).toHaveCount(0);
  expect(fs.existsSync(UPLOADED)).toBe(false);
});

test('an SVG is refused and the App Store icon stays', async ({ page }) => {
  const player = row(page, 'com.example.player');
  await player.getByLabel('Upload the icon for Example+').setInputFiles({ name: 'icon.svg', mimeType: 'image/svg+xml', buffer: SVG });
  await expect(player.getByRole('alert')).toContainText('Use a PNG or JPEG file.');
  await expect(player).toContainText('App Store');
  await page.reload();
  await expect(row(page, 'com.example.player')).toContainText('App Store');
});

test('the App Store country is checked before saving, then saves to the settings file', async ({ page }) => {
  const field = page.getByLabel('App Store country');
  await expect(field).toHaveValue('us');
  await field.fill('g1');
  await page.getByRole('button', { name: 'Save changes' }).click();
  await expect(page.getByText('Use a two-letter country code, like us or gb.')).toBeVisible();

  await field.fill('GB');
  await expect(field).toHaveValue('gb');
  await page.getByRole('button', { name: 'Save changes' }).click();
  await expect(page.getByText(/Saved at/)).toBeVisible();
  const saved = JSON.parse(fs.readFileSync(SETTINGS_FILE, 'utf8')) as { settings: { icon_storefront: string } };
  expect(saved.settings.icon_storefront).toBe('gb');
});
