import { expect, test, type Page } from '@playwright/test';
import { baseUrl, nav, openPage, seedHousehold, settled, shot } from './_shared';

// Shots for tutorial 4, Rules: the four ways a rule starts (sun, schedule, Home Assistant sensor, one-of state list)
// and the rules list. Runs on the `household` backend; nothing here saves, so every shot starts from the same rules.
test.describe.configure({ mode: 'serial' });

/** Freeze CSS transitions so a shot never catches a toggle or tile halfway between states. */
async function snap(page: Page, name: string, clip?: { width: number; height: number }) {
  await page.addStyleTag({ content: '*, *::before, *::after { transition: none !important; animation: none !important; }' });
  await shot(page, name, clip);
}

// Tall enough that the sticky save bar sits below the last row each shot is about.
const EDITOR = { width: 1280, height: 1120 };
const trigger = (page: Page, name: string) => page.getByRole('radio', { name }).check();

test.beforeAll(async ({ playwright }) => {
  // Seed once, even if start-here.spec.ts already did on this run (it names the same rules).
  const request = await playwright.request.newContext({ baseURL: baseUrl('household') });
  const { settings } = await (await request.get('/api/settings')).json() as { settings: { rules: { name: string }[] } };
  if (!settings.rules.some((r) => r.name === 'Weekday mornings')) await seedHousehold(request, baseUrl('household'));
  await request.dispose();
});

test('sun: start before sunset, end after it', async ({ browser }) => {
  const page = await openPage(browser, 'household', EDITOR);
  await nav(page, '#/rules/new');
  await page.locator('#name').fill('Sunset view');
  await page.locator('#source').selectOption({ label: 'Camera' });
  await trigger(page, 'Sun');
  await page.locator('#event').selectOption({ label: 'Sunset' });
  await page.getByLabel('Start offset').fill('30');
  await page.getByLabel('Start before or after').selectOption({ label: 'before sunset' });
  await page.getByLabel('End offset').fill('90');
  await page.getByLabel('End before or after').selectOption({ label: 'after sunset' });
  await expect(page.locator('.readback__text')).toContainText('sunset');
  await settled(page);
  await snap(page, 't04-rule-sun');
  await page.close();
});

test('schedule: weekends, 10 PM to 1 AM', async ({ browser }) => {
  const page = await openPage(browser, 'household', EDITOR);
  await nav(page, '#/rules/new');
  await page.locator('#name').fill('Late weekends');
  await page.locator('#source').selectOption({ label: 'Camera' });
  await trigger(page, 'Schedule');
  await page.getByRole('button', { name: 'Weekends' }).click();
  await page.locator('#t-start').fill('22:00');
  await page.locator('#t-end').fill('01:00');
  await expect(page.getByText('Next day')).toBeVisible();
  await settled(page);
  await snap(page, 't04-rule-schedule');
  await page.close();
});

test('sensor: a Home Assistant entity above a number, limited to active hours', async ({ browser }) => {
  const page = await openPage(browser, 'household', { width: 1280, height: 1420 });
  await nav(page, '#/rules/new');
  await page.locator('#name').fill('Nursery loud');
  await page.locator('#source').selectOption({ label: 'Nursery' });
  await trigger(page, 'Sensor');
  await page.getByRole('button', { name: /Pick an entity/ }).click();
  await page.getByRole('combobox', { name: 'Search Home Assistant entities' }).fill('sound');
  await page.getByRole('option', { name: /Nursery room sound level/ }).click();
  await page.getByRole('radio', { name: 'Above' }).check();
  await page.getByLabel('Value', { exact: true }).fill('55');
  await page.getByRole('switch', { name: 'Only between' }).check();
  await expect(page.locator('.readback__text')).toContainText('above 55 dB');
  await settled(page);
  await snap(page, 't04-rule-sensor');
  await page.close();
});

test('any-of: a sensor that matches one of several states', async ({ browser }) => {
  const page = await openPage(browser, 'household', { width: 1280, height: 1250 });
  await nav(page, '#/rules/new');
  await page.locator('#name').fill('Food on the way');
  await page.locator('#source').selectOption({ label: 'Nursery' });
  await trigger(page, 'Sensor');
  await page.getByRole('button', { name: /Pick an entity/ }).click();
  await page.getByRole('combobox', { name: 'Search Home Assistant entities' }).fill('food order');
  await page.getByRole('option', { name: /Food order status/ }).click();
  await expect(page.getByText('sensor.food_order_status')).toBeVisible();
  await page.getByRole('radio', { name: 'One of' }).check();
  await page.getByRole('button', { name: 'Remove on' }).click(); // switching from Equals carries its `on` over as a chip
  const states = page.getByRole('textbox', { name: 'Add a state' });
  for (const state of ['out_for_delivery', 'arriving_soon', 'dropoff_arrived']) {
    await states.fill(state);
    await page.keyboard.press('Enter');
  }
  await expect(page.getByRole('button', { name: 'Remove arriving_soon' })).toBeVisible();
  await settled(page);
  await snap(page, 't04-rule-any-of');
  await page.close();
});

test('rules list: the top rule that matches plays', async ({ browser }) => {
  const page = await openPage(browser, 'household', { width: 1280, height: 560 });
  await nav(page, '#/rules');
  await expect(page.locator('.rules .row__title').first()).toBeVisible();
  await snap(page, 't04-rules-list');
  await page.close();
});
