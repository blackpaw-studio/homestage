import { expect, test } from '@playwright/test';
import { baseUrl, nav, openPage, seedHousehold, shot } from './_shared';

// Start-here shots for the docs site: the setup wizard's first step and the dashboard.
test('setup-find: the wizard on first run', async ({ browser }) => {
  const page = await openPage(browser, 'unconfigured', { width: 700, height: 780 });
  await nav(page, '#/setup');
  await expect(page.getByRole('heading', { name: 'Find your HomeView' })).toBeVisible();
  await shot(page, 'setup-find');
  await page.close();
});

test('dashboard: a configured install with a few rules', async ({ browser, playwright }) => {
  const request = await playwright.request.newContext({ baseURL: baseUrl('household') });
  await seedHousehold(request, baseUrl('household'));
  await request.dispose();
  const page = await openPage(browser, 'household');
  await nav(page, '#/');
  await expect(page.getByRole('heading', { name: /Next show/ })).toBeVisible();
  await expect(page.getByText('Up next')).toBeVisible();
  await shot(page, 'dashboard');
  await page.close();
});
