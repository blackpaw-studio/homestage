import { expect, test, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { OUT, baseUrl, nav, openPage, settled, shot } from './_shared';

// Tutorial 5: Delivery and Progress cards from Home Assistant entities, added through the gallery.
// The backend is shared with other specs, so the settings are put back when this file is done.
test.describe.configure({ mode: 'serial' });

const MODE = 'configured';
const origin = baseUrl(MODE);
const sheet = (page: Page) => page.getByRole('dialog');
const add = (page: Page) => sheet(page).getByRole('button', { name: 'Add', exact: true });

async function pickEntity(page: Page, label: string, search: string, name: RegExp) {
  await sheet(page).getByRole('button', { name: new RegExp(`^${label}`) }).click();
  await page.getByRole('combobox', { name: 'Search Home Assistant entities' }).fill(search);
  await page.getByRole('option', { name }).click();
}

/** The gallery sheet alone, tight to its edges: the page behind it is dimmed and says nothing. The sheet scrolls
 *  inside a fixed maximum height, so lift that for the shot and capture every row. */
async function sheetShot(page: Page, name: string) {
  await page.addStyleTag({ content: '.sheet { max-height: none !important; }' });
  fs.mkdirSync(OUT, { recursive: true });
  await sheet(page).screenshot({ path: path.join(OUT, `${name}.png`) });
}

/** One settings group (a `section.group`) on its own, so a long editor page shows just the part a step is about. */
async function groupShot(page: Page, labelledBy: string, name: string) {
  fs.mkdirSync(OUT, { recursive: true });
  await page.locator(`section[aria-labelledby="${labelledBy}"]`).screenshot({ path: path.join(OUT, `${name}.png`) });
}

let original: { settings_version: number; settings: unknown } | null = null;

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

test('gallery grid with the Delivery and Progress tiles', async ({ browser }) => {
  const page = await openPage(browser, MODE, { width: 900, height: 1300 });
  await nav(page, '#/rules');
  await page.getByRole('button', { name: 'Add from gallery' }).click();
  await expect(sheet(page).getByRole('button', { name: /^Delivery/ })).toBeVisible();
  await expect(sheet(page).getByRole('button', { name: /^Progress/ })).toBeVisible();
  await settled(page);
  await sheetShot(page, 'cards-gallery-grid');
  await page.close();
});

test('Delivery topic, roles prefilled from the order status', async ({ browser }) => {
  const page = await openPage(browser, MODE, { width: 900, height: 2000 });
  await nav(page, '#/rules');
  await page.getByRole('button', { name: 'Add from gallery' }).click();
  await sheet(page).getByRole('button', { name: /^Delivery/ }).click();
  await expect(add(page)).toBeDisabled();
  await pickEntity(page, 'Order status', 'food order', /Food order status/);
  await expect(sheet(page).getByRole('button', { name: /^Arrives .*Food ETA/ })).toBeVisible();
  await expect(sheet(page).getByRole('button', { name: /^Courier location .*Food courier/ })).toBeVisible();
  await settled(page);
  await sheetShot(page, 'cards-delivery-topic');
  await add(page).click();
  await expect(sheet(page)).toHaveAccessibleName('Add from gallery');
  await page.close();
});

test('Progress topic, roles prefilled from the status', async ({ browser }) => {
  const page = await openPage(browser, MODE, { width: 900, height: 2200 });
  await nav(page, '#/rules');
  await page.getByRole('button', { name: 'Add from gallery' }).click();
  await sheet(page).getByRole('button', { name: /^Progress/ }).click();
  await pickEntity(page, 'Status', 'printer print status', /Printer print status/);
  await expect(sheet(page).getByRole('button', { name: /^Ends .*Printer end time/ })).toBeVisible();
  await expect(sheet(page).getByRole('button', { name: /^Backdrop .*Printer camera/ })).toBeVisible();
  await settled(page);
  await sheetShot(page, 'cards-progress-topic');
  await add(page).click();
  await expect(sheet(page)).toHaveAccessibleName('Add from gallery');
  await page.close();
});

test('the Delivery card source with its roles and preview', async ({ browser }) => {
  const page = await openPage(browser, MODE, { width: 1280, height: 900 });
  await nav(page, '#/sources/food');
  await expect(page.locator('#card-layout')).toHaveValue('delivery');
  await expect(page.locator('#role-status')).toBeVisible();
  const preview = page.getByRole('img', { name: /Preview of the saved card/ });
  await expect.poll(() => preview.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
  await settled(page);
  await shot(page, 'cards-delivery-source');
  await groupShot(page, 'g-roles', 'cards-delivery-roles');
  await page.close();
});

test('the Delivery rule and the states it plays in', async ({ browser }) => {
  const page = await openPage(browser, MODE, { width: 1280, height: 1100 });
  await nav(page, '#/rules');
  await page.getByRole('link', { name: /^Food/ }).first().click();
  await expect(page.getByRole('group', { name: 'Matches when it’s' })).toBeVisible();
  await settled(page);
  await groupShot(page, 'g-trigger', 'cards-delivery-rule');
  await page.close();
});

test('the Progress card source with its roles and details', async ({ browser }) => {
  const page = await openPage(browser, MODE, { width: 1280, height: 900 });
  await nav(page, '#/sources/printer');
  await expect(page.locator('#card-layout')).toHaveValue('progress');
  await expect(page.locator('#progress-end')).toBeVisible();
  const preview = page.getByRole('img', { name: /Preview of the saved card/ });
  await expect.poll(() => preview.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
  await settled(page);
  await shot(page, 'cards-progress-source');
  await groupShot(page, 'g-progress', 'cards-progress-roles');
  await page.close();
});
