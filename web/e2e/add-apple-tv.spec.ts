import { expect, test } from '@playwright/test';
import { GALLERY_PORT } from '../playwright.config';

test.use({ baseURL: `http://localhost:${GALLERY_PORT}` });

test('Add Apple TV, find by IP: Check shows progress while the address is probed, and blocks a second submit', async ({ page }) => {
  let probes = 0;
  let release: () => void = () => undefined;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/api/apple-tvs/scan', async (route) => {
    probes += 1;
    await gate;
    await route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ error: 'not_found' }) });
  });
  await page.goto('/#/apple-tvs/add');
  await page.getByRole('button', { name: 'Enter IP instead' }).click();
  await page.getByLabel('Apple TV’s IP address').fill('192.0.2.99');
  await page.getByRole('button', { name: 'Check', exact: true }).click();

  const checking = page.getByRole('button', { name: 'Checking…' });
  await expect(checking).toBeDisabled();
  await expect(checking).toHaveAttribute('aria-busy', 'true');
  await expect(page.getByRole('status').filter({ hasText: 'Checking 192.0.2.99…' })).toBeVisible();
  if (process.env.ATV_SHOT) await page.screenshot({ path: process.env.ATV_SHOT });
  await page.getByLabel('Apple TV’s IP address').press('Enter');
  expect(probes).toBe(1);

  release();
  await expect(page.getByText('Nothing answered at 192.0.2.99.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Check', exact: true })).toBeEnabled();
  expect(probes).toBe(1);
});
