import { expect, test } from '@playwright/test';
import { baseUrl, nav, openPage, seedHousehold, settled, shot } from './_shared';

// Tutorial 8 (Play now): the dashboard's Play now menu, on the `household` backend (seeded the same way as
// start-here.spec.ts, once). It only opens the menu: the e2e fake director records Play now without playing.
test('t08: the dashboard Play now menu', async ({ browser, playwright }) => {
  const origin = baseUrl('household');
  const request = await playwright.request.newContext({ baseURL: origin });
  const current = (await (await request.get('/api/settings')).json()) as { settings: { sources: Array<{ id: string }> } };
  if (!current.settings.sources.some((s) => s.id === 'nursery')) await seedHousehold(request, origin);
  await request.dispose();

  const page = await openPage(browser, 'household');
  await nav(page, '#/');
  await page.getByRole('button', { name: 'Play now' }).click();
  const menu = page.getByRole('menu', { name: 'Play a source now' });
  await expect(menu.getByRole('menuitem', { name: /Camera/ })).toBeFocused();
  await expect(menu.getByText('Plays above every rule for 60 min, or until you stop it.')).toBeVisible();
  await settled(page);
  await shot(page, 't08-play-now-menu');

  await page.close();
});
