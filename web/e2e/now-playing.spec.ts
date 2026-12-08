import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { NP_DATA_DIR, NP_PORT } from '../playwright.config';

// This backend has a fake Apple TV (tests/e2e_server.py): Living Room Apple TV takes PIN 1234 for
// both codes, then plays Severance in the TV app with artwork. Its library starts empty.
test.use({ baseURL: `http://localhost:${NP_PORT}` });
test.describe.configure({ mode: 'serial' });

interface NpSettings {
  sources: Array<{ id: string; kind?: string; now_playing?: { device_id: string } }>;
  rules: Array<{ id: string; source_id: string; trigger: { type: string; device_id?: string; apps?: string[] } }>;
}
const saved = () => (JSON.parse(fs.readFileSync(path.join(NP_DATA_DIR, 'settings.json'), 'utf8')) as { settings: NpSettings }).settings;

test.beforeEach(async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-06T12:00:00-05:00'));
});

test('Add Apple TV pairs both codes, then a Now Playing source draws its preview', async ({ page }) => {
  await page.goto('/#/settings');
  await page.getByRole('region', { name: 'Apple TVs' }).getByRole('link', { name: 'Add Apple TV' }).click();
  await expect(page).toHaveURL(/#\/apple-tvs\/add$/);

  // Find, then the two-code plan.
  await expect(page.getByRole('radio', { name: /Living Room Apple TV/ })).toBeChecked();
  await page.getByRole('button', { name: 'Continue' }).click();
  await page.getByRole('button', { name: 'Show first code' }).click();

  // Code 1 (AirPlay): a wrong code locks the boxes until a new code shows.
  const pin = page.getByLabel('4-digit code from your Apple TV');
  await pin.fill('9999');
  await page.getByRole('button', { name: 'Continue' }).click();
  await expect(page.getByRole('button', { name: 'Show a new code' })).toBeVisible();
  await page.getByRole('button', { name: 'Show a new code' }).click();
  await expect(pin).toHaveValue('');
  await pin.fill('1234');
  await page.getByRole('button', { name: 'Continue' }).click();

  // Code 2 (Companion) asks for its own code as it opens.
  await expect(page.getByRole('heading', { name: 'One more code' })).toBeVisible();
  await expect(pin).toBeEditable();
  await pin.fill('1234');
  await page.getByRole('button', { name: 'Finish' }).click();
  await expect(page.getByRole('heading', { name: 'Living Room Apple TV is ready' })).toBeVisible();
  // The link is still connecting as Done opens (the fake's first connect fails); the count arrives
  // once it connects: a 1 s backoff, then the next 5 s Apple TV poll.
  await expect(page.getByText('It’s paired for what’s playing and for its 5 apps.')).toBeVisible({ timeout: 15_000 });

  // Done offers a source for it; the source editor opens on the Now Playing kind with it picked.
  await page.getByRole('link', { name: 'Make a Now Playing source' }).click();
  await expect(page.getByRole('radio', { name: 'Now Playing' })).toBeChecked();
  await expect(page.getByRole('radio', { name: /Living Room Apple TV/ })).toBeChecked();
  await page.locator('#name').fill('Living Room TV');
  await page.getByRole('button', { name: 'Save source' }).click();

  await expect(page).toHaveURL(/#\/sources\/living-room-tv$/);
  const preview = page.getByRole('img', { name: /Preview: what Living Room Apple TV is playing/ });
  await expect(preview).toBeVisible();
  await expect.poll(() => preview.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
  await expect(page.getByText(/Live from Living Room Apple TV/)).toBeVisible();
  const source = saved().sources.find((s) => s.id === 'living-room-tv');
  expect(source?.kind).toBe('now_playing');
  expect(source?.now_playing?.device_id).toBeTruthy();
});

test('a Now Playing rule with an app filter saves and reads back', async ({ page }) => {
  await page.goto('/#/rules/new');
  await page.locator('#name').fill('TV time');
  await page.locator('#source').selectOption({ label: 'Living Room TV' });
  await page.getByRole('radio', { name: 'Now Playing' }).check();

  // With one Apple TV it's picked already, and what it plays shows in the facts.
  await expect(page.locator('.combo__picked')).toContainText('Living Room Apple TV');
  await expect(page.locator('.readback dd.is-live')).toHaveText('Playing · TV');

  // Pick two apps from the list, which stays open while choosing.
  await page.getByRole('combobox', { name: 'Apps' }).fill('net');
  await page.getByRole('option', { name: /Netflix/ }).click();
  await page.getByRole('combobox', { name: 'Apps' }).fill('');
  await page.getByRole('option', { name: /^TV/ }).first().click();
  await expect(page.locator('.chips-box .chip')).toHaveCount(2);
  await page.keyboard.press('Escape');

  await expect(page.locator('.readback__text')).toContainText('while Living Room Apple TV plays in');
  await expect(page.locator('.readback__text')).toContainText('Other apps don’t start it.');
  await page.getByRole('button', { name: 'Save rule' }).click();
  await expect(page).toHaveURL(/#\/rules$/);

  const rule = saved().rules.find((r) => r.trigger.type === 'now_playing');
  expect(rule?.source_id).toBe('living-room-tv');
  expect([...(rule?.trigger.apps ?? [])].sort()).toEqual(['com.apple.TVWatchList', 'com.netflix.Netflix']);
});
