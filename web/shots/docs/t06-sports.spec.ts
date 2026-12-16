import { expect, test, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { OUT, baseUrl, nav, openPage, settled } from './_shared';

// Tutorial 6: follow a team's live score, and play the camera while their game is on, from the gallery's
// "My team" topic. The backend is shared with other specs, so the settings are put back when this file is done.
test.describe.configure({ mode: 'serial' });

const MODE = 'configured';
const origin = baseUrl(MODE);
const TEAM = 'New York Knicks';
const sheet = (page: Page) => page.getByRole('dialog');

/** Save a screenshot of `target` as `<name>.png`. */
async function elementShot(target: { screenshot: (o: { path: string }) => Promise<unknown> }, name: string) {
  fs.mkdirSync(OUT, { recursive: true });
  await target.screenshot({ path: path.join(OUT, `${name}.png`) });
}

let original: { settings_version: number; settings: unknown } | null = null;
let ruleId = '';

test.beforeAll(async ({ playwright }) => {
  const request = await playwright.request.newContext({ baseURL: origin });
  original = await (await request.get('/api/settings')).json();
  await request.dispose();
});

test.afterAll(async ({ playwright }) => {
  if (original === null) return;
  const request = await playwright.request.newContext({ baseURL: origin });
  const current = await (await request.get('/api/settings')).json();
  const put = await request.put('/api/settings', {
    headers: { Origin: origin },
    data: { settings_version: current.settings_version, settings: original.settings },
  });
  expect(put.ok(), await put.text()).toBe(true);
  await request.dispose();
});

test('My team topic with a team picked and the camera switch on', async ({ browser }) => {
  const page = await openPage(browser, MODE, { width: 900, height: 1300 });
  await nav(page, '#/rules');
  await page.getByRole('button', { name: 'Add from gallery' }).click();
  await sheet(page).getByRole('button', { name: /^My team/ }).click();
  await sheet(page).getByLabel('League').selectOption('nba');
  await sheet(page).getByLabel('Team', { exact: true }).selectOption({ label: TEAM });
  await sheet(page).getByRole('switch', { name: /Also play the camera while the game is on/ }).check();
  await expect(sheet(page).getByLabel('Play', { exact: true })).toBeVisible();
  await settled(page);
  await page.addStyleTag({ content: '.sheet { max-height: none !important; }' });
  await elementShot(sheet(page), 'sports-gallery-topic');
  await sheet(page).getByRole('button', { name: 'Add', exact: true }).click();
  await expect(sheet(page)).toHaveAccessibleName('Add from gallery');
  await page.close();
});

test('the Team game is live rule, as the gallery saved it', async ({ browser, playwright }) => {
  const request = await playwright.request.newContext({ baseURL: origin });
  const current = await (await request.get('/api/settings')).json();
  await request.dispose();
  const rule = (current.settings.rules as Array<{ id: string; trigger: { type: string } }>).find((r) => r.trigger.type === 'sports');
  expect(rule).toBeTruthy();
  ruleId = rule?.id ?? '';
  const page = await openPage(browser, MODE, { width: 1280, height: 1000 });
  await nav(page, `#/rules/${ruleId}`);
  await expect(page.getByRole('radio', { name: 'Team game is live' })).toBeChecked();
  await expect(page.getByLabel('Team', { exact: true })).toHaveValue(/.+/);
  await settled(page);
  await elementShot(page.locator('section[aria-labelledby="g-trigger"]'), 'sports-rule-trigger');
  await page.close();
});

test('the score activity on the Activities page', async ({ browser }) => {
  const page = await openPage(browser, MODE, { width: 1280, height: 1400 });
  await nav(page, '#/activities');
  const group = page.locator('section.group').filter({ hasText: 'Reads live scores from ESPN' }).first();
  await expect(group).toBeVisible();
  await settled(page);
  await elementShot(group, 'sports-activity');
  await page.close();
});
