import { expect, test, type Locator } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { HA_NP_DATA_DIR, HA_NP_PORT } from '../playwright.config';

// This backend's canned Home Assistant has Kitchen Speaker (tests/e2e_server.py --seed-ha-player):
// an HA media player playing Tidewater in its own app, with artwork. No pairing is involved.
test.use({ baseURL: `http://localhost:${HA_NP_PORT}` });
test.describe.configure({ mode: 'serial' });

const PLAYER = 'media_player.kitchen_speaker';

interface Saved {
  sources: Array<{ id: string; kind?: string; now_playing?: { device_id?: string; entity_id?: string } }>;
  rules: Array<{ id: string; trigger: { type: string; device_id?: string; entity_id?: string; apps?: string[] } }>;
}
const saved = () => (JSON.parse(fs.readFileSync(path.join(HA_NP_DATA_DIR, 'settings.json'), 'utf8')) as { settings: Saved }).settings;

/** The preview's pixel at (x, y) as fractions of its size: where the card draws the artwork. */
const pixel = (img: Locator, x: number, y: number) => img.evaluate((el: HTMLImageElement, [fx, fy]) => {
  const canvas = document.createElement('canvas');
  canvas.width = el.naturalWidth;
  canvas.height = el.naturalHeight;
  const ctx = canvas.getContext('2d');
  if (!ctx || !el.naturalWidth) return [0, 0, 0];
  ctx.drawImage(el, 0, 0);
  return Array.from(ctx.getImageData(Math.round(fx * el.naturalWidth), Math.round(fy * el.naturalHeight), 1, 1).data.slice(0, 3));
}, [x, y] as const);

test.beforeEach(async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-06T12:00:00-05:00'));
});

test('a Now Playing source on an HA media player draws its artwork, and the player reports its title', async ({ page }) => {
  await page.goto('/#/sources/new');
  await page.locator('#name').fill('Kitchen');
  await page.getByRole('radio', { name: 'Now Playing' }).check();
  await page.getByRole('radio', { name: 'Home Assistant media player' }).check();
  await page.getByRole('button', { name: /Media player/ }).click();
  await page.getByRole('combobox', { name: 'Search Home Assistant entities' }).fill('kitchen');
  await page.getByRole('option', { name: /Kitchen Speaker/ }).click();
  await page.getByRole('button', { name: 'Save source' }).click();

  await expect(page).toHaveURL(/#\/sources\/kitchen$/);
  expect(saved().sources.find((s) => s.id === 'kitchen')?.now_playing).toEqual({ entity_id: PLAYER });
  const preview = page.getByRole('img', { name: /Preview: what Kitchen Speaker is playing/ });
  await expect(preview).toBeVisible();
  await expect(page.getByText(/Live from Kitchen Speaker/)).toBeVisible();
  // The artwork (a warm red field) sits where the card draws it; without art that spot is dark.
  await expect.poll(async () => (await pixel(preview, 0.35, 0.2))[0], { timeout: 10_000 }).toBeGreaterThan(150);
  const player = await (await page.request.get(`/api/ha-players/${PLAYER}`)).json();
  expect(player).toMatchObject({ status: 'connected', play_state: 'playing', title: 'Tidewater', name: 'Kitchen Speaker' });
});

test('a while-playing rule on the HA player matches it now', async ({ page }) => {
  await page.goto('/#/rules/new');
  await page.locator('#name').fill('Kitchen music');
  await page.locator('#source').selectOption({ label: 'Kitchen' });
  await page.getByRole('radio', { name: 'Now Playing' }).check();
  await page.getByRole('radio', { name: 'Home Assistant media player' }).check();
  await page.getByRole('button', { name: /Media player/ }).click();
  await page.getByRole('combobox', { name: 'Search Home Assistant entities' }).fill('kitchen');
  await page.getByRole('option', { name: /Kitchen Speaker/ }).click();

  // The player is saved on a source, so its live state shows; the app it's playing is offered.
  await expect(page.locator('.readback dd.is-live')).toHaveText('Playing · Kitchen Speaker');
  await page.getByRole('combobox', { name: 'Apps' }).click();
  await page.getByRole('option', { name: /Kitchen Speaker/ }).click();
  await expect(page.locator('.readback dt', { hasText: 'Matches now' }).locator('xpath=following-sibling::dd[1]')).toHaveText('Yes');

  await page.getByRole('button', { name: 'Save rule' }).click();
  await expect(page).toHaveURL(/#\/rules$/);
  const rule = saved().rules.find((r) => r.id === 'kitchen-music');
  expect(rule?.trigger).toMatchObject({ type: 'now_playing', entity_id: PLAYER, apps: ['Kitchen Speaker'] });
  expect(rule?.trigger.device_id).toBeUndefined();
});
