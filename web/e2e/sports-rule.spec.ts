import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { E2E_DATA_DIR } from '../playwright.config';

const SETTINGS_FILE = path.join(E2E_DATA_DIR, 'settings.json');
interface SavedRule { name: string; source_id: string; trigger: { type: string; team?: string } }
const savedRules = () => (JSON.parse(fs.readFileSync(SETTINGS_FILE, 'utf8')) as { settings: { rules: SavedRule[] } }).settings.rules;

test('a Team game is live rule saves its team from the League and Team pickers', async ({ page }) => {
  await page.goto('/#/rules/new');
  await page.locator('#name').fill('Hawks game');
  await page.getByRole('radio', { name: 'Team game is live' }).check();

  await page.getByRole('button', { name: 'Save rule' }).click();
  const team = page.getByLabel('Team', { exact: true });
  await expect(team).toHaveAttribute('aria-invalid', 'true');
  await expect(page.locator('.group__foot').getByText('Pick a team')).toBeVisible();

  await page.getByLabel('League').selectOption('nba');
  await team.selectOption({ label: 'Atlanta Hawks' });
  await expect(page.locator('.readback__text')).toContainText('while Atlanta Hawks’ game is live');
  await page.getByRole('button', { name: 'Save rule' }).click();
  await expect(page.getByText(/Saved at/)).toBeVisible();

  const rule = savedRules().find((r) => r.name === 'Hawks game');
  expect(rule?.trigger).toEqual({ type: 'sports', team: 'sports.nba_1' });
});
