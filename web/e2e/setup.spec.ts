import { expect, test } from '@playwright/test';
import { SETUP_PORT } from '../playwright.config';

// This backend starts with no receiver and a fake pyatv (tests/e2e_server.py): Living Room and
// Kitchen are HomeViews, Den is an Apple TV, the PIN is 1234, and the host has two addresses.
test.use({ baseURL: `http://localhost:${SETUP_PORT}` });
test.describe.configure({ mode: 'serial' });

test('Find by IP: the Check button shows progress while the address is probed, and blocks a second submit', async ({ page }) => {
  let probes = 0;
  let release: () => void = () => undefined;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/api/receiver/scan', async (route) => {
    probes += 1;
    await gate;
    await route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ error: 'not_found' }) });
  });
  await page.goto('/#/setup');
  await page.getByRole('button', { name: 'Enter IP instead' }).click();
  await page.getByLabel('HomeView’s IP address').fill('192.0.2.99');
  await page.getByRole('button', { name: 'Check', exact: true }).click();

  const checking = page.getByRole('button', { name: 'Checking…' });
  await expect(checking).toBeDisabled();
  await expect(checking).toHaveAttribute('aria-busy', 'true');
  await expect(page.getByRole('status').filter({ hasText: 'Checking 192.0.2.99…' })).toBeVisible();
  await page.getByLabel('HomeView’s IP address').press('Enter');
  expect(probes).toBe(1);

  release();
  await expect(page.getByText('Nothing answered at 192.0.2.99.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Check', exact: true })).toBeEnabled();
  expect(probes).toBe(1);
});

test('first run: the dashboard opens the wizard, which pairs, tests and commits Living Room', async ({ page }) => {
  await page.goto('/');
  await expect(page).toHaveURL(/#\/setup$/);
  await expect(page.getByRole('list', { name: 'Step 1 of 4: Find' })).toBeVisible();

  // Find: HomeViews first, other AirPlay devices under "May work, not supported".
  await expect(page.getByRole('radio', { name: /Living Room/ })).toBeVisible();
  await expect(page.getByText('May work, not supported')).toBeVisible();
  await page.getByRole('radio', { name: /Living Room/ }).check();
  await page.getByRole('button', { name: 'Continue' }).click();

  // Pair: a wrong code, then a new code and the right one.
  await expect(page.getByRole('heading', { name: 'Pair with Living Room' })).toBeVisible();
  await page.getByRole('button', { name: 'Show code on HomeView' }).click();
  const pin = page.getByLabel('4-digit code from your HomeView');
  await pin.fill('4719');
  await page.getByRole('button', { name: 'Pair', exact: true }).click();
  await expect(page.getByRole('alert').filter({ hasText: 'That code didn’t match' })).toBeVisible();
  await expect(pin).toHaveValue('4719');
  await page.getByRole('button', { name: 'Show a new code' }).click();
  await expect(pin).toHaveValue('');
  await pin.fill('1234');
  await page.getByRole('button', { name: 'Pair', exact: true }).click();

  // Network: the address on Living Room's subnet is recommended and preselected.
  await expect(page.getByRole('list', { name: 'Step 3 of 4: Network' })).toBeVisible();
  await expect(page.getByRole('radio', { name: /192\.168\.1\.10/ })).toBeChecked();
  await page.getByRole('button', { name: 'Continue' }).click();

  // Test: the card plays; "I see it" commits.
  await expect(page.getByText('On your HomeView now')).toBeVisible();
  await expect(page.getByText('Streaming from')).toBeVisible();
  // The dashboard, opened beside the running test, has Play now off and says why.
  const dashboard = await page.context().newPage();
  await dashboard.goto('/#/');
  const play = dashboard.getByRole('button', { name: 'Play now' });
  await expect(play).toBeDisabled();
  await expect(play).toHaveAccessibleDescription('Set up your HomeView first');
  await dashboard.close();
  await page.getByRole('button', { name: 'I see it' }).click();
  await expect(page.getByRole('heading', { name: 'You’re all set' })).toBeVisible();

  // The receiver is in use: Settings shows it, and the dashboard no longer redirects.
  await page.getByRole('link', { name: 'Settings' }).click();
  const receiver = page.getByRole('region', { name: 'Receiver' });
  await expect(receiver.getByText('Living Room')).toBeVisible();
  await expect(receiver.getByRole('link', { name: 'Re-pair' })).toBeVisible();
  await expect(page.getByText('Set up your HomeView')).toHaveCount(0);
  await page.goto('/');
  await expect(page).not.toHaveURL(/#\/setup/);
  await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible();
});

test('Cancel while re-pairing changes nothing', async ({ page }) => {
  await page.goto('/#/setup/repair');
  await expect(page.getByRole('heading', { name: 'Re-pair Living Room' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Show code on HomeView' })).toBeEnabled();
  await page.getByRole('button', { name: 'Show code on HomeView' }).click();
  await expect(page.getByLabel('4-digit code from your HomeView')).toBeVisible();
  await page.getByRole('button', { name: 'Cancel' }).click();
  await expect(page).toHaveURL(/#\/settings$/);
  const receiver = page.getByRole('region', { name: 'Receiver' });
  await expect(receiver.getByText('Living Room')).toBeVisible();
  await expect(page.getByText('Set up your HomeView')).toHaveCount(0);
});
