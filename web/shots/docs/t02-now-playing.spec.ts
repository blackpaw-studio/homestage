import { expect, test, type APIRequestContext, type Locator, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { OUT, baseUrl, nav, openPage, settled, shot } from './_shared';

// Tutorial 2 (Now Playing): an Apple TV (the `configured` backend's fake Living Room Apple TV, PIN 1234 for both
// codes) and a Home Assistant media player (the `haPlayer` backend's Kitchen Speaker). Both specs put the backend
// back as they found it, so other tutorials' specs on the same backends see no Apple TV, source or rule of ours.
test.describe.configure({ mode: 'serial' });

const WIZARD = { width: 700, height: 780 };

async function regionShot(target: Locator, name: string): Promise<void> {
  fs.mkdirSync(OUT, { recursive: true });
  await target.screenshot({ path: path.join(OUT, `${name}.png`) });
}

async function settings(request: APIRequestContext) {
  return (await request.get('/api/settings')).json() as Promise<{ settings_version: number; settings: Record<string, unknown> }>;
}

/** Put `before` back (the saved settings from the start of a spec). */
async function restore(request: APIRequestContext, origin: string, before: Record<string, unknown>) {
  const current = await settings(request);
  const put = await request.put('/api/settings', {
    headers: { Origin: origin },
    data: { settings_version: current.settings_version, settings: before },
  });
  expect(put.ok(), await put.text()).toBe(true);
}

async function previewLoaded(page: Page, name: string) {
  const preview = page.getByRole('img', { name: new RegExp(`Preview: what ${name} is playing`) });
  await expect(preview).toBeVisible();
  await expect.poll(() => preview.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
  await expect(page.getByText(new RegExp(`Live from ${name}`))).toBeVisible();
}

test('t02 Apple TV: Add Apple TV with two codes, a Now Playing source, a rule', async ({ browser, playwright }) => {
  const origin = baseUrl('configured');
  const request = await playwright.request.newContext({ baseURL: origin });
  const before = (await settings(request)).settings;

  const wizard = await openPage(browser, 'configured', WIZARD);
  await nav(wizard, '#/settings');
  await expect(wizard.getByRole('heading', { name: 'Apple TVs' })).toBeVisible();
  await regionShot(wizard.getByRole('region', { name: 'Apple TVs' }), 't02-settings-apple-tvs');
  await wizard.getByRole('region', { name: 'Apple TVs' }).getByRole('link', { name: 'Add Apple TV' }).click();

  await expect(wizard.getByRole('radio', { name: /Living Room Apple TV/ })).toBeChecked();
  await shot(wizard, 't02-atv-find');
  await wizard.getByRole('button', { name: 'Continue' }).click();
  await expect(wizard.getByRole('heading', { name: 'Two codes, once' })).toBeVisible();
  await shot(wizard, 't02-atv-two-codes');
  await wizard.getByRole('button', { name: 'Show first code' }).click();

  await expect(wizard.getByRole('heading', { name: 'Type the AirPlay code' })).toBeVisible();
  const pin = wizard.getByLabel('4-digit code from your Apple TV');
  await pin.fill('1234');
  await shot(wizard, 't02-atv-code1');
  await wizard.getByRole('button', { name: 'Continue' }).click();

  await expect(wizard.getByRole('heading', { name: 'One more code' })).toBeVisible();
  await expect(pin).toBeEditable();
  await pin.fill('1234');
  await shot(wizard, 't02-atv-code2');
  await wizard.getByRole('button', { name: 'Finish' }).click();

  await expect(wizard.getByRole('heading', { name: 'Living Room Apple TV is ready' })).toBeVisible();
  // The link connects a moment after Done opens; the app count arrives with the next poll.
  await expect(wizard.getByText('It’s paired for what’s playing and for its 5 apps.')).toBeVisible({ timeout: 15_000 });
  await shot(wizard, 't02-atv-ready');

  // The source: Done opens the editor with the Now Playing kind and the Apple TV picked.
  await wizard.setViewportSize({ width: 1280, height: 820 });
  await wizard.getByRole('link', { name: 'Make a Now Playing source' }).click();
  await expect(wizard.getByRole('radio', { name: 'Now Playing' })).toBeChecked();
  await expect(wizard.getByRole('radio', { name: /Living Room Apple TV/ })).toBeChecked();
  await wizard.locator('#name').fill('Living Room TV');
  await settled(wizard);
  await shot(wizard, 't02-source-apple-tv');
  await wizard.getByRole('button', { name: 'Save source' }).click();
  await expect(wizard).toHaveURL(/#\/sources\/living-room-tv$/);
  await previewLoaded(wizard, 'Living Room Apple TV');
  await shot(wizard, 't02-source-apple-tv-saved');

  // The rule: While it plays.
  await nav(wizard, '#/rules/new');
  await wizard.locator('#name').fill('TV time');
  await wizard.locator('#source').selectOption({ label: 'Living Room TV' });
  await wizard.getByRole('radio', { name: 'Now Playing' }).check();
  await expect(wizard.locator('.readback dd.is-live')).toHaveText('Playing · TV');
  await shot(wizard, 't02-rule-apple-tv');
  await wizard.close();

  // Put the backend back: no Apple TV, no source, no rule of ours.
  await restore(request, origin, before);
  const devices = (await (await request.get('/api/apple-tvs')).json()) as { devices: Array<{ id: string }> };
  for (const device of devices.devices) {
    const gone = await request.delete(`/api/apple-tvs/${device.id}`, { headers: { Origin: origin } });
    expect(gone.ok(), await gone.text()).toBe(true);
  }
  await request.dispose();
});

test('t02 Home Assistant: a Now Playing source and rule on a media player', async ({ browser, playwright }) => {
  const origin = baseUrl('haPlayer');
  const request = await playwright.request.newContext({ baseURL: origin });
  const before = (await settings(request)).settings;

  const page = await openPage(browser, 'haPlayer');
  await nav(page, '#/sources/new');
  await page.locator('#name').fill('Kitchen');
  await page.getByRole('radio', { name: 'Now Playing' }).check();
  await page.getByRole('radio', { name: 'Home Assistant media player' }).check();
  await page.getByRole('button', { name: /Media player/ }).click();
  await page.getByRole('combobox', { name: 'Search Home Assistant entities' }).fill('kitchen');
  await expect(page.getByRole('option', { name: /Kitchen Speaker/ })).toBeVisible();
  await shot(page, 't02-source-ha-pick');
  await page.getByRole('option', { name: /Kitchen Speaker/ }).click();
  await page.getByRole('button', { name: 'Save source' }).click();
  await expect(page).toHaveURL(/#\/sources\/kitchen$/);
  await previewLoaded(page, 'Kitchen Speaker');
  await shot(page, 't02-source-ha');

  await nav(page, '#/rules/new');
  await page.locator('#name').fill('Kitchen music');
  await page.locator('#source').selectOption({ label: 'Kitchen' });
  await page.getByRole('radio', { name: 'Now Playing' }).check();
  await page.getByRole('radio', { name: 'Home Assistant media player' }).check();
  await page.getByRole('button', { name: /Media player/ }).click();
  await page.getByRole('combobox', { name: 'Search Home Assistant entities' }).fill('kitchen');
  await page.getByRole('option', { name: /Kitchen Speaker/ }).click();
  await expect(page.locator('.readback dd.is-live')).toHaveText('Playing · Kitchen Speaker');
  await shot(page, 't02-rule-ha');
  await page.close();

  await restore(request, origin, before);
  await request.dispose();
});
