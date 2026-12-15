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

const sheet = (page: Page) => page.getByRole('dialog', { name: 'Add from gallery' });
const recipe = (page: Page, title: string) => sheet(page).locator('li.recipe').filter({ has: page.getByRole('heading', { name: title }) });

test.beforeEach(async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-06T12:00:00-05:00'));
});

test('add Rain from the dashboard sheet and find it on Activities', async ({ page, request }) => {
  await change(request, (s) => ({ ...s, activities: (s.activities ?? []).filter((a) => a.entity !== 'weather.rain') }));
  await page.goto('/');
  await page.getByRole('button', { name: 'Add from gallery' }).click();
  await expect(sheet(page)).toBeVisible();
  await recipe(page, 'Rain in the next hour').getByRole('button', { name: 'Add', exact: true }).click();
  await expect(recipe(page, 'Rain in the next hour').getByText('Added')).toBeVisible();
  expect(saved().activities?.some((a) => a.entity === 'weather.rain')).toBe(true);

  await page.keyboard.press('Escape');
  await expect(sheet(page)).toHaveCount(0);
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Activities' }).click();
  await expect(page.getByRole('heading', { name: /Rain/ }).first()).toBeVisible();
});

test('Esc closes the sheet and returns focus to its opener, and Tab never leaves the dialog', async ({ page }) => {
  await page.goto('/');
  const opener = page.getByRole('button', { name: 'Add from gallery' });
  await opener.click();
  await expect(sheet(page)).toBeVisible();
  expect(await page.evaluate(() => document.activeElement?.closest('[role="dialog"]') !== null)).toBe(true);
  for (let i = 0; i < 40; i += 1) {
    await page.keyboard.press(i % 2 ? 'Tab' : 'Shift+Tab');
    expect(await page.evaluate(() => document.activeElement?.closest('[role="dialog"]') !== null)).toBe(true);
  }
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

test('Team game is live adds a sports rule, and Now Playing adds its source and rule together', async ({ page }) => {
  await page.goto('/#/rules');
  await page.getByRole('button', { name: 'Add from gallery' }).click();

  const live = recipe(page, 'Team game is live');
  await live.getByRole('button', { name: 'Set up' }).click();
  await live.getByLabel('Team', { exact: true }).selectOption({ index: 1 });
  await live.getByRole('button', { name: 'Add', exact: true }).click();
  await expect(live.getByRole('button', { name: 'Added — add another' })).toBeFocused();

  const playing = recipe(page, 'Now Playing');
  await playing.getByRole('button', { name: 'Set up' }).click();
  await playing.getByRole('button', { name: 'Add', exact: true }).click();
  await expect(playing.getByRole('status')).toHaveText('Added');
  await expect(playing.getByRole('status')).toBeFocused();

  const s = saved();
  expect(s.rules.find((r) => r.trigger.type === 'sports')?.trigger.team).toMatch(/^sports\.nba_\d+$/);
  const source = s.sources.find((x) => x.kind === 'now_playing');
  expect(source?.now_playing?.device_id).toBe('living-room-apple-tv');
  expect(s.rules.find((r) => r.trigger.type === 'now_playing')?.source_id).toBe(source?.id);

  await page.keyboard.press('Escape');
  await expect(page.getByRole('link', { name: /Team game|game/ }).first()).toBeVisible();
});

test('a full list shows the reason instead of an Add button', async ({ page, request }) => {
  await change(request, (s) => ({
    ...s,
    activities: Array.from({ length: 10 }, (_, i) => ({
      id: null, name: `Rain ${i}`, enabled: true, entity: 'weather.rain', template: { type: 'rain', attribute: 'forecast' }, active_when: null,
    })) as unknown as Settings['activities'],
  }));
  await page.goto('/#/gallery');
  const teams = recipe(page, 'Team games');
  await expect(teams.getByText('Activities are full (10). Remove one to add this.')).toBeVisible();
  await expect(teams.getByRole('button')).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(sheet(page)).toHaveCount(0);
  await expect(page).toHaveURL(/#\/$/);
});
