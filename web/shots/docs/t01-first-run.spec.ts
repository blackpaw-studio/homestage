import { expect, test, type Page } from '@playwright/test';
import { nav, openPage, shot } from './_shared';

// Tutorial 1 (First run): the setup wizard on a fresh install, step by step. The e2e fake backend has Living Room
// and Kitchen (HomeViews), Den (an Apple TV), the PIN 1234, and a host with two addresses.
// setup-find.png comes from start-here.spec.ts.
const WIZARD = { width: 700, height: 780 };

const FAKE_HOST = '192.168.1.10';
const DOC_HOST = '198.51.100.10';

/** The fake host sits on 192.168.1.x, which the shots server's re-addressed HomeViews (198.51.100.x) are not
 *  on, so the wizard would not recommend it. Show the host on the HomeView's documentation subnet instead:
 *  rewrite the address list the page receives, and map the address back in what it sends. */
async function onHomeViewSubnet(page: Page): Promise<void> {
  await page.route('**/api/receiver/interfaces', async (route) => {
    const net = await (await route.fetch()).json() as { addresses: Array<{ ip: string; same_network: boolean }>; recommended: string | null };
    const addresses = net.addresses.map((a) => (a.ip === FAKE_HOST ? { ...a, ip: DOC_HOST, same_network: true } : a));
    await route.fulfill({ json: { ...net, addresses, recommended: DOC_HOST } });
  });
  await page.route('**/api/receiver/*', async (route) => {
    const body = route.request().postData();
    if (route.request().method() === 'POST' && body?.includes(DOC_HOST)) {
      await route.continue({ postData: body.replaceAll(DOC_HOST, FAKE_HOST) });
    } else {
      await route.fallback();
    }
  });
}

test('t01: the setup wizard from Find to "You’re all set"', async ({ browser }) => {
  const page = await openPage(browser, 'unconfigured', WIZARD);
  await onHomeViewSubnet(page);
  await nav(page, '#/');
  await expect(page).toHaveURL(/#\/setup$/);

  // Find, by address.
  await page.getByRole('button', { name: 'Enter IP instead' }).click();
  await expect(page.getByLabel('HomeView’s IP address')).toBeVisible();
  await shot(page, 't01-find-ip');
  await page.getByRole('button', { name: 'Back' }).click();

  // Find, from the list.
  await page.getByRole('radio', { name: /Living Room/ }).check();
  await shot(page, 't01-find-picked');
  await page.getByRole('button', { name: 'Continue' }).click();

  // Pair: show the code, type it.
  await expect(page.getByRole('heading', { name: 'Pair with Living Room' })).toBeVisible();
  await shot(page, 't01-pair');
  await page.getByRole('button', { name: 'Show code on HomeView' }).click();
  await expect(page.getByRole('heading', { name: 'Type the code on your HomeView' })).toBeVisible();
  await page.getByLabel('4-digit code from your HomeView').fill('1234');
  await expect(page.getByRole('button', { name: 'Pair', exact: true })).toBeEnabled();
  await shot(page, 't01-pair-code');
  await page.getByRole('button', { name: 'Pair', exact: true }).click();

  // Network: the address on the HomeView's subnet is preselected.
  await expect(page.getByRole('heading', { name: 'Pick the streaming address' })).toBeVisible();
  await shot(page, 't01-network');
  await page.getByRole('button', { name: 'Continue' }).click();

  // Test picture.
  await expect(page.getByRole('heading', { name: 'Look at your HomeView' })).toBeVisible();
  await expect(page.getByText('On your HomeView now')).toBeVisible();
  await expect(page.getByRole('button', { name: 'I see it' })).toBeEnabled();
  await shot(page, 't01-test');
  await page.getByRole('button', { name: 'I see it' }).click();

  await expect(page.getByRole('heading', { name: 'You’re all set' })).toBeVisible();
  await shot(page, 't01-done');
  await page.close();
});
