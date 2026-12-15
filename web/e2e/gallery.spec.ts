import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { GALLERY_DATA_DIR, GALLERY_PORT } from '../playwright.config';

// Its own backend (Living Room Apple TV paired), so it can run beside the serial smoke spec.
const ORIGIN = `http://localhost:${GALLERY_PORT}`;
test.use({ baseURL: ORIGIN });
test.describe.configure({ mode: 'serial' });

interface Settings {
  sources: Array<{ id: string; kind?: string; now_playing?: { device_id: string } }>;
  rules: Array<{ id: string; name: string; source_id: string; trigger: { type: string; team?: string; device_id?: string } }>;
  activities?: Array<{ id: string; name: string; entity: string }>;
  [key: string]: unknown;
}
const saved = () => (JSON.parse(fs.readFileSync(path.join(GALLERY_DATA_DIR, 'settings.json'), 'utf8')) as { settings: Settings }).settings;

/** Replace the saved settings through the API, as another tab would. */
async function change(request: APIRequestContext, edit: (s: Settings) => Settings) {
  const current = await (await request.get('/api/settings')).json();
  const put = await request.put('/api/settings', {
    headers: { Origin: ORIGIN },
    data: { settings_version: current.settings_version, settings: edit(current.settings) },
  });
  expect(put.ok(), await put.text()).toBe(true);
}

const sheet = (page: Page) => page.getByRole('dialog');
const tile = (page: Page, title: string) => sheet(page).getByRole('button', { name: new RegExp(`^${title}`) });
const add = (page: Page) => sheet(page).getByRole('button', { name: 'Add', exact: true });

test.beforeEach(async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-06T12:00:00-05:00'));
});

test('add Rain from the dashboard sheet and find it on Activities', async ({ page, request }) => {
  await change(request, (s) => ({ ...s, activities: (s.activities ?? []).filter((a) => a.entity !== 'weather.rain') }));
  await page.goto('/');
  await page.getByRole('button', { name: 'Add from gallery' }).click();
  await expect(sheet(page)).toHaveAccessibleName('Add from gallery');
  await tile(page, 'Rain').click();
  await expect(sheet(page)).toHaveAccessibleName('Rain');
  await add(page).click();
  // Back on the grid: the tile has its check and focus is on it.
  await expect(sheet(page)).toHaveAccessibleName('Add from gallery');
  // Only the card was added; the camera rule is still on offer, so the tile has no check.
  await expect(tile(page, 'Rain')).toHaveAccessibleName('Rain');
  await expect(tile(page, 'Rain')).toBeFocused();
  expect(saved().activities?.some((a) => a.entity === 'weather.rain')).toBe(true);

  await page.keyboard.press('Escape');
  await expect(sheet(page)).toHaveCount(0);
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Activities' }).click();
  await expect(page.getByRole('heading', { name: /Rain/ }).first()).toBeVisible();
});

test('My team with the camera switch on adds the score card and the game rule in one save', async ({ page }) => {
  await page.goto('/#/rules');
  await page.getByRole('button', { name: 'Add from gallery' }).click();
  await tile(page, 'My team').click();
  await sheet(page).getByLabel('Team', { exact: true }).selectOption({ index: 1 });
  const camera = sheet(page).getByRole('switch', { name: /Also play the camera while the game is on/ });
  await expect(camera).not.toBeChecked();
  await camera.check();
  await expect(sheet(page).getByLabel('Camera', { exact: true })).toBeVisible();
  await add(page).click();
  await expect(sheet(page)).toHaveAccessibleName('Add from gallery');
  await expect(tile(page, 'My team')).toBeFocused();

  const s = saved();
  const team = s.activities?.find((a) => a.entity.startsWith('sports.nba_'));
  expect(team).toBeTruthy();
  expect(s.rules.find((r) => r.trigger.type === 'sports')?.trigger.team).toBe(team?.entity);
});

test('Esc closes the sheet and returns focus to its opener; Tab stays inside; Back returns to the tile', async ({ page }) => {
  await page.goto('/');
  const opener = page.getByRole('button', { name: 'Add from gallery' });
  await opener.click();
  await expect(sheet(page)).toBeVisible();
  const inside = () => page.evaluate(() => document.activeElement?.closest('[role="dialog"]') !== null);
  expect(await inside()).toBe(true);
  for (let i = 0; i < 30; i += 1) {
    await page.keyboard.press(i % 2 ? 'Tab' : 'Shift+Tab');
    expect(await inside()).toBe(true);
  }
  await tile(page, 'Mornings').click();
  await expect(sheet(page)).toHaveAccessibleName('Mornings');
  await sheet(page).getByRole('button', { name: 'Back' }).click();
  await expect(tile(page, 'Mornings')).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(sheet(page)).toHaveCount(0);
  await expect(opener).toBeFocused();
});

test('a press on the backdrop closes the sheet; one inside the panel does not', async ({ page }) => {
  await page.goto('/#/rules');
  await page.getByRole('button', { name: 'Add from gallery' }).click();
  await sheet(page).getByRole('heading', { name: 'Add from gallery' }).click();
  await expect(sheet(page)).toBeVisible();
  await page.mouse.click(8, 8);
  await expect(sheet(page)).toHaveCount(0);
});

test('Now Playing creates its source and rule together, then every player has one', async ({ page }) => {
  await page.goto('/#/rules');
  await page.getByRole('button', { name: 'Add from gallery' }).click();
  await tile(page, 'Now Playing').click();
  await expect(sheet(page).getByLabel('Player')).toHaveValue('atv:living-room-apple-tv');
  await add(page).click();
  await expect(tile(page, 'Now Playing')).toHaveAccessibleName('Now Playing Added');

  const s = saved();
  const source = s.sources.find((x) => x.kind === 'now_playing');
  expect(source?.now_playing?.device_id).toBe('living-room-apple-tv');
  expect(s.rules.find((r) => r.trigger.type === 'now_playing')?.source_id).toBe(source?.id);

  await tile(page, 'Now Playing').click();
  await expect(sheet(page).getByText('Now Playing is already added.')).toBeVisible();
  await expect(add(page)).toHaveCount(0);
});

test('a full list shows the reason and disables Add; closing a deep link sends focus to the page', async ({ page, request }) => {
  await change(request, (s) => ({
    ...s,
    activities: Array.from({ length: 10 }, (_, i) => ({
      id: null, name: `Rain ${i}`, enabled: true, entity: 'weather.rain', template: { type: 'rain', attribute: 'forecast' }, active_when: null,
    })) as unknown as Settings['activities'],
  }));
  await page.goto('/#/gallery');
  await tile(page, 'My team').click();
  await expect(sheet(page).getByText('Activities are full (10). Remove one to add this.')).toBeVisible();
  await expect(add(page)).toBeDisabled();
  await page.keyboard.press('Escape');
  await expect(sheet(page)).toHaveCount(0);
  await expect(page).toHaveURL(/#\/$/);
  expect(await page.evaluate(() => document.activeElement?.tagName)).toBe('MAIN');
});
