import { expect, test, type Page } from '@playwright/test';
import { baseUrl, nav, openPage, restoreSettings, settled, shot, snapshotSettings, type SettingsSnapshot } from './_shared';

// Shots for tutorial 7, Weather alerts and rain. Neither needs Home Assistant. The fake backend has no live NWS or
// rain feed, so the rule editor's "No alert data yet." / "No rain data yet." note shows, as it would before the first poll.
test.describe.configure({ mode: 'serial' });

// The gallery tests add the Weather alerts and Rain activities; put the backend back when this file is done.
const origin = baseUrl('configured');
let original: SettingsSnapshot | null = null;

test.beforeAll(async ({ playwright }) => {
  const request = await playwright.request.newContext({ baseURL: origin });
  original = await snapshotSettings(request);
  await request.dispose();
});

test.afterAll(async ({ playwright }) => {
  if (original === null) return;
  const request = await playwright.request.newContext({ baseURL: origin });
  await restoreSettings(request, origin, original);
  await request.dispose();
});

/** Freeze CSS transitions so a shot never catches a toggle or tile halfway between states. */
async function snap(page: Page, name: string, clip?: { width: number; height: number }) {
  await page.addStyleTag({ content: '*, *::before, *::after { transition: none !important; animation: none !important; }' });
  await shot(page, name, clip);
}

const sheet = (page: Page) => page.getByRole('dialog');
const tile = (page: Page, title: string) => sheet(page).getByRole('button', { name: new RegExp(`^${title}`) });
const EDITOR = { width: 1280, height: 1150 };

test('gallery: the Weather alerts topic', async ({ browser }) => {
  const page = await openPage(browser, 'configured', { width: 1280, height: 700 });
  await nav(page, '#/activities');
  await page.getByRole('button', { name: 'Add from gallery' }).first().click();
  await tile(page, 'Weather alerts').click();
  await expect(sheet(page)).toHaveAccessibleName('Weather alerts');
  await snap(page, 't07-gallery-alerts');
  await sheet(page).getByRole('button', { name: 'Add', exact: true }).click();
  await expect(sheet(page)).toHaveAccessibleName('Add from gallery');
  await page.close();
});

test('gallery: the Rain topic with its camera rule switched on', async ({ browser }) => {
  const page = await openPage(browser, 'configured', { width: 1280, height: 760 });
  await nav(page, '#/activities');
  await page.getByRole('button', { name: 'Add from gallery' }).first().click();
  await tile(page, 'Rain').click();
  await expect(sheet(page)).toHaveAccessibleName('Rain');
  await sheet(page).getByRole('switch', { name: /Also play the camera when rain is near/ }).check();
  await expect(sheet(page).getByRole('switch', { name: /Also play the camera when rain is near/ })).toBeChecked();
  await snap(page, 't07-gallery-rain');
  await sheet(page).getByRole('button', { name: 'Add', exact: true }).click();
  await expect(sheet(page)).toHaveAccessibleName('Add from gallery');
  await page.close();
});

test('activities: the rain and weather-alert activities beside the clock', async ({ browser }) => {
  const page = await openPage(browser, 'configured', { width: 1280, height: 1300 });
  await nav(page, '#/activities');
  await expect(page.getByRole('heading', { name: /Weather alerts/ }).first()).toBeVisible();
  await expect(page.getByRole('heading', { name: /Rain/ }).first()).toBeVisible();
  await settled(page);
  await snap(page, 't07-activities');
  await page.close();
});

test('rule: a weather alert at or above a severity', async ({ browser }) => {
  const page = await openPage(browser, 'configured', EDITOR);
  await nav(page, '#/rules/new');
  await page.locator('#name').fill('Severe weather');
  await page.locator('#source').selectOption({ label: 'Camera' });
  await page.getByRole('radio', { name: 'Weather' }).check();
  await page.locator('#weather-condition').selectOption({ label: 'Weather alert active' });
  await page.locator('#weather-severity').selectOption({ label: 'Severe or worse' });
  await expect(page.getByText('Home Assistant isn’t configured')).toHaveCount(0);
  await settled(page);
  await snap(page, 't07-rule-alert');
  await page.close();
});

test('rule: rain expected within N minutes', async ({ browser }) => {
  const page = await openPage(browser, 'configured', EDITOR);
  await nav(page, '#/rules/new');
  await page.locator('#name').fill('Rain soon');
  await page.locator('#source').selectOption({ label: 'Camera' });
  await page.getByRole('radio', { name: 'Weather' }).check();
  await page.locator('#weather-condition').selectOption({ label: 'Rain expected within…' });
  await page.locator('#weather-within').fill('20');
  await settled(page);
  await snap(page, 't07-rule-rain');
  await page.close();
});

test('settings: the rain source and the optional Pirate Weather key', async ({ browser }) => {
  const page = await openPage(browser, 'configured', { width: 1280, height: 540 });
  await nav(page, '#/settings');
  await expect(page.locator('#weather-provider')).toBeVisible();
  await page.evaluate(() => window.scrollTo(0, (document.querySelector('#g-weather')?.getBoundingClientRect().top ?? 0) + window.scrollY - 110));
  await settled(page);
  await snap(page, 't07-settings-weather');
  await page.close();
});
