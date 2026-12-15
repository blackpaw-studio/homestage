import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { SHOTS_SETUP_PORT } from '../playwright.shots.config';

// Regenerates the README's UI screenshots: `npm run shots` (see web/package.json). Output goes to
// SHOTS_OUT (default ../docs/images). Run locally, never against the remote browser server: macOS fonts are the
// look the README shows, and a PW_TEST_CONNECT_WS_ENDPOINT in the environment would switch to Linux fonts. Same viewport and crops as the committed images: 1280 × 820 at 2×
// for the dashboard and card source, a 1280 × 520 crop for the rules list, 700 × 780 for the wizard.
const OUT = process.env.SHOTS_OUT ?? path.resolve(import.meta.dirname, '../../docs/images');
interface Settings { sources: unknown[]; rules: unknown[]; [key: string]: unknown }
test.describe.configure({ mode: 'serial' });

// The server's clock is frozen (tests/e2e_server.py FIXED_NOW); freeze the browser at the same instant.
test.beforeEach(async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-06T12:00:00-05:00'));
});

/** The fresh backend has one rule and the stream source. Add a sound-triggered nursery card and a weekday
 *  schedule, as a household would have, so the dashboard's Up next and the rules list have something to show. */
async function seedHousehold(request: APIRequestContext, origin: string) {
  const save = async (change: (settings: Settings) => Settings) => {
    const current = await (await request.get('/api/settings')).json();
    const put = await request.put('/api/settings', {
      headers: { Origin: origin },
      data: { settings_version: current.settings_version, settings: change(current.settings) },
    });
    expect(put.ok(), await put.text()).toBe(true);
  };
  // New items go up with a null id; the server names them from their title.
  await save((settings) => ({
    ...settings,
    sources: [...settings.sources, {
      id: null, name: 'Nursery', kind: 'card',
      card: {
        title: 'Nursery', highlight_field: 0, image_entity: null, map: null,
        fields: [
          { label: 'Sound level', entity_id: 'sensor.nursery_room_sound_level', attribute: null },
          { label: 'Temperature', entity_id: 'sensor.nursery_room_temperature', attribute: null },
          { label: 'Lamp', entity_id: 'light.nursery_lamp', attribute: null },
        ],
      },
    }],
  }));
  await save((settings) => ({
    ...settings,
    rules: [...settings.rules,
      {
        id: null, name: 'Nursery noise', enabled: true, source_id: 'nursery',
        trigger: { type: 'ha_state', entity_id: 'binary_sensor.nursery_room_noise', match: { equals: 'on' }, hold_after_min: 5, max_min: null },
        active_hours: { start: '19:00', end: '07:00' },
      },
      {
        id: null, name: 'Weekday mornings', enabled: true, source_id: 'camera',
        trigger: { type: 'schedule', days: ['mon', 'tue', 'wed', 'thu', 'fri'], start: '07:00', end: '08:30' },
        active_hours: null,
      },
    ],
  }));
}

const shot = (page: Page, name: string, clip?: { width: number; height: number }) =>
  page.screenshot({ path: path.join(OUT, `${name}.png`), ...(clip ? { clip: { x: 0, y: 0, ...clip } } : {}) });
const settled = async (page: Page) => {
  await page.evaluate(() => document.fonts.ready);
  await page.waitForLoadState('networkidle');
};

test('dashboard', async ({ page, request, baseURL }) => {
  fs.mkdirSync(OUT, { recursive: true });
  await seedHousehold(request, baseURL ?? '');
  await page.goto('/');
  await expect(page.getByRole('heading', { name: /Next show/ })).toBeVisible();
  await expect(page.getByText('Up next')).toBeVisible();
  await settled(page);
  await shot(page, 'ui-dashboard');
});

test('rules', async ({ page }) => {
  await page.goto('/#/rules');
  await expect(page.locator('.rules .row__title').first()).toBeVisible();
  await settled(page);
  await shot(page, 'ui-rules', { width: 1280, height: 520 });
});

test('setup gallery with a recipe set up', async ({ page }) => {
  await page.goto('/#/gallery');
  const sheet = page.getByRole('dialog', { name: 'Add from gallery' });
  await expect(sheet).toBeVisible();
  const live = sheet.locator('li.recipe').filter({ has: page.getByRole('heading', { name: 'Team game is live' }) });
  await live.getByRole('button', { name: 'Set up' }).click();
  await live.getByLabel('Team', { exact: true }).selectOption({ label: 'New York Knicks' });
  await sheet.getByRole('heading', { name: 'When to play' }).evaluate((el) => el.scrollIntoView({ block: 'start' }));
  await settled(page);
  await shot(page, 'ui-gallery');
});

test('a progress card source with its preview', async ({ page }) => {
  await page.goto('/#/sources/new');
  await page.locator('#name').fill('Washer');
  await page.getByRole('radio', { name: 'Card' }).check();
  await page.locator('#card-title').fill('Washer');
  await page.locator('#card-layout').selectOption('progress');
  const fields = [['Done', 'finish'], ['Started', 'start'], ['Cycle', 'cycle'], ['Program', 'program']];
  for (const [n, [label, key]] of fields.entries()) {
    if (n > 0) await page.getByRole('button', { name: 'Add field' }).click();
    await page.getByLabel(`Label of field ${n + 1}`).fill(label);
    await page.getByRole('button', { name: /Choose an entity/ }).last().click();
    await page.getByRole('combobox', { name: 'Search Home Assistant entities' }).fill(`washer ${key}`);
    await expect(page.getByRole('option', { name: new RegExp(`Washer ${key}`) })).toBeVisible();
    await page.keyboard.press('Enter');
  }
  await page.locator('#progress-end').selectOption({ label: 'Done' });
  await page.locator('#progress-start').selectOption({ label: 'Started' });
  for (const [n, label] of ['Cycle', 'Program'].entries()) {
    await page.getByRole('button', { name: 'Add detail' }).click();
    await page.locator(`#progress-detail-${n}`).selectOption({ label });
  }
  await page.getByRole('button', { name: 'Save source' }).click();
  await expect(page).toHaveURL(/#\/sources\/washer$/);
  const preview = page.getByRole('img', { name: /Preview of the saved card/ });
  await expect.poll(() => preview.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
  await settled(page);
  await shot(page, 'ui-card-source');
});

test('setup wizard, step 1', async ({ browser }) => {
  const page = await browser.newPage({ baseURL: `http://localhost:${SHOTS_SETUP_PORT}`, viewport: { width: 700, height: 780 }, deviceScaleFactor: 2 });
  await page.clock.setFixedTime(new Date('2026-12-06T12:00:00-05:00'));
  await page.goto('/#/setup');
  await expect(page.getByRole('heading', { name: 'Find your HomeView' })).toBeVisible();
  await page.getByRole('radio', { name: /Living Room/ }).check();
  await settled(page);
  await shot(page, 'ui-setup');
  await page.close();
});
