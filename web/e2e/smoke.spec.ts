import { expect, test, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { E2E_DATA_DIR } from '../playwright.config';

const SETTINGS_FILE = path.join(E2E_DATA_DIR, 'settings.json');
interface SettingsFile {
  settings: {
    retry_count: number;
    sources: Array<{ id: string; name: string; crop: { x: number; y: number; size: number } | null }>;
    rules: Array<{ id: string; name: string; source_id: string; trigger: { type: string } }>;
  };
}
const saved = () => (JSON.parse(fs.readFileSync(SETTINGS_FILE, 'utf8')) as SettingsFile).settings;
const fieldValue = async (page: Page, id: string) => Number(await page.locator(id).inputValue());
const nav = (page: Page) => page.getByRole('navigation', { name: 'Main' });

test.describe.configure({ mode: 'serial' });

// The server's clock is frozen (tests/e2e_server.py FIXED_NOW); freeze the browser at the same instant.
test.beforeEach(async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-06T12:00:00-05:00'));
});

test('dashboard shows the next show, and Play now opens a source menu', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { name: /Next show/ })).toBeVisible();
  await expect(page.getByText('Up next')).toBeVisible();
  await page.getByRole('button', { name: 'Play now' }).click();
  const menu = page.getByRole('menu', { name: 'Play a source now' });
  await expect(menu.getByRole('menuitem', { name: /Camera/ })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(menu).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Play now' })).toBeFocused();
});

test('the favicon is served from the built UI', async ({ request }) => {
  const res = await request.get('/favicon.ico');
  expect(res.status()).toBe(200);
});

test('Skip today shows the paused banner and Resume clears it', async ({ page }) => {
  await page.goto('/');
  const banner = page.getByRole('status').filter({ hasText: 'Paused' });
  await expect(banner).toHaveCount(0);
  await page.getByRole('button', { name: 'Skip today' }).click();
  await expect(banner).toContainText(/Skipped until/);
  await banner.getByRole('button', { name: 'Resume' }).click();
  await expect(banner).toHaveCount(0);
});

test('a new source saves, then its crop drags and persists across a reload and to disk', async ({ page }) => {
  await page.goto('/#/sources');
  await page.getByRole('link', { name: 'Add source' }).click();
  await page.locator('#name').fill('Porch cam');
  await page.locator('#url').fill('rtsps://192.168.1.41:7441/porch');
  await expect(page.getByText('RTSP · TCP')).toBeVisible();
  await page.getByRole('button', { name: 'Save source' }).click();

  await expect(page).toHaveURL(/#\/sources\/porch-cam$/);
  const square = page.locator('.sq');
  await expect(square).toBeVisible();
  const before = await fieldValue(page, '#c-x');
  await square.scrollIntoViewIfNeeded(); // the Kind row puts the square below the fold; mouse moves don't scroll
  const box = (await square.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 - 80, box.y + box.height / 2, { steps: 8 });
  await page.mouse.up();
  const moved = await fieldValue(page, '#c-x');
  expect(moved).toBeLessThan(before);
  expect(moved % 2).toBe(0);
  await expect(page.getByText('1 unsaved change')).toBeVisible();
  await page.getByRole('button', { name: 'Save source' }).click();
  await expect(page.getByText(/Saved at/)).toBeVisible();

  await page.reload();
  await expect(page.locator('.sq')).toBeVisible();
  expect(await fieldValue(page, '#c-x')).toBe(moved);
  expect(saved().sources.find((s) => s.id === 'porch-cam')?.crop).toMatchObject({ x: moved, size: 2160 });
});

test('a schedule rule on the new source saves, and reorders from the keyboard', async ({ page }) => {
  await page.goto('/#/rules/new');
  await page.locator('#name').fill('Porch nights');
  await page.locator('#source').selectOption({ label: 'Porch cam' });
  await page.getByRole('radio', { name: 'Schedule' }).check();
  await page.getByRole('button', { name: 'Weekends' }).click();
  await page.locator('#t-start').fill('22:00');
  await page.locator('#t-end').fill('01:00');
  await expect(page.getByText('Next day')).toBeVisible();
  await expect(page.locator('.readback__text')).toContainText('Plays Porch cam on Weekends, 10:00 PM to 1:00 AM the next morning.');
  await page.getByRole('button', { name: 'Save rule' }).click();

  await expect(page).toHaveURL(/#\/rules$/);
  const titles = page.locator('.rules .row__title');
  await expect(titles).toHaveText(['Golden hour', 'Porch nights']);
  await page.getByRole('button', { name: 'Move Porch nights up' }).focus();
  await page.keyboard.press('Enter');
  await expect(page.getByText('Porch nights is now rule 1 of 2. Saved.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Move Porch nights down' })).toBeFocused();

  await page.reload();
  await expect(titles).toHaveText(['Porch nights', 'Golden hour']);
  expect(saved().rules.map((r) => [r.name, r.source_id, r.trigger.type])).toEqual([
    ['Porch nights', 'porch-cam', 'schedule'],
    ['Golden hour', 'camera', 'sun'],
  ]);
});

test('the sensor picker searches Home Assistant and fills the readback', async ({ page }) => {
  await page.goto('/#/rules/new');
  await page.getByRole('radio', { name: 'Sensor' }).check();
  await page.getByRole('button', { name: /Pick an entity/ }).click();
  await page.getByRole('combobox', { name: 'Search Home Assistant entities' }).fill('sound');
  await expect(page.getByRole('option', { name: /Nursery room sound level/ })).toBeVisible();
  await page.keyboard.press('Enter');
  await expect(page.locator('.combo__picked .state-chip')).toHaveText('41 dB');
  await page.getByRole('radio', { name: 'Above' }).check();
  await page.getByLabel('Value').fill('55');
  await expect(page.locator('.readback__text')).toContainText('while Nursery room sound level is above 55 dB');
});

test('a settings edit saves to the settings file', async ({ page }) => {
  await page.goto('/#/settings');
  await page.locator('#retries').fill('5');
  await expect(page.getByText('1 unsaved change')).toBeVisible();
  await page.getByRole('button', { name: 'Save changes' }).click();
  await expect(page.getByText(/Saved at/)).toBeVisible();
  expect(saved().retry_count).toBe(5);
  await page.reload();
  await expect(page.locator('#retries')).toHaveValue('5');
});

test('an invalid edit is refused before anything is sent', async ({ page }) => {
  await page.goto('/#/sources/new');
  await page.locator('#name').fill('Bad');
  await page.locator('#url').fill('ftp://cam.example/x');
  await expect(page.getByText('Can’t grab a frame')).toBeVisible();
  await page.getByRole('button', { name: 'Save source' }).click();
  await expect(page.getByText('Use an http(s) or rtsp(s) URL.')).toBeVisible();
  await expect(page.getByText('Nothing was saved.')).toBeVisible();
  expect(saved().sources.map((s) => s.name)).not.toContain('Bad');
});

test.describe('unsaved edits survive navigation', () => {
  const prompt = (page: Page) => page.getByRole('status').filter({ hasText: 'Discard your unsaved changes?' });

  test('clicking another page asks first; Keep editing stays with the edit intact', async ({ page }) => {
    await page.goto('/#/sources/camera');
    await page.locator('#url').fill('https://cam.example/changed.m3u8');
    await nav(page).getByRole('link', { name: 'Rules' }).click();
    await expect(prompt(page)).toBeVisible();
    await page.getByRole('button', { name: 'Keep editing' }).click();
    await expect(prompt(page)).toHaveCount(0);
    expect(new URL(page.url()).hash).toBe('#/sources/camera');
    await expect(page.locator('#url')).toHaveValue('https://cam.example/changed.m3u8');
  });

  test('browser Back is guarded too, and Discard then leaves', async ({ page }) => {
    await page.goto('/');
    await nav(page).getByRole('link', { name: 'Settings' }).click();
    await page.locator('#retries').fill('7');
    await expect(page.getByText('1 unsaved change')).toBeVisible();
    // The editor reports dirtiness to the Back guard from a passive effect, which runs a frame after
    // the text appears; let it flush so Back is not racing it.
    await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => setTimeout(done, 0))));
    await page.goBack();
    await expect(prompt(page)).toBeVisible();
    expect(new URL(page.url()).hash).toBe('#/settings');
    await expect(page.locator('#retries')).toHaveValue('7');
    await prompt(page).getByRole('button', { name: 'Discard' }).click();
    await expect(page.getByRole('heading', { name: /Next show/ })).toBeVisible();
  });

  test('a clean page navigates without asking', async ({ page }) => {
    await page.goto('/#/settings');
    await nav(page).getByRole('link', { name: 'Sources' }).click();
    await expect(page.getByRole('heading', { name: 'Sources' })).toBeVisible();
    await expect(prompt(page)).toHaveCount(0);
  });
});

test('an edit to a rule deleted elsewhere offers save-as-new and never brings back the old id', async ({ page, request, baseURL }) => {
  await page.goto('/#/rules/golden-hour');
  await page.locator('#name').fill('Golden hour again');

  const current = await (await request.get('/api/settings')).json();
  const rules = current.settings.rules.filter((r: { id: string }) => r.id !== 'golden-hour');
  const put = await request.put('/api/settings', {
    headers: { Origin: baseURL ?? '' },
    data: { settings_version: current.settings_version, settings: { ...current.settings, rules } },
  });
  expect(put.ok()).toBe(true);

  await page.getByRole('button', { name: 'Save rule' }).click();
  await expect(page.getByText('This rule was deleted elsewhere')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Save rule' })).toBeDisabled();
  expect(saved().rules.map((r) => r.id)).not.toContain('golden-hour');

  await page.getByRole('button', { name: 'Save as new rule' }).click();
  await expect(page).toHaveURL(/#\/rules$/);
  await expect(page.locator('.rules .row__title').filter({ hasText: 'Golden hour again' })).toBeVisible();
  const again = saved().rules.find((r) => r.name === 'Golden hour again');
  expect(again?.id).toBeTruthy();
  expect(again?.id).not.toBe('golden-hour');
});

// ---- info cards -----------------------------------------------------------------------------

interface CardFile {
  map_tiles: { url_template: string; attribution: string; api_key?: string | null };
  sources: Array<{ id: string; kind?: string; card?: { title: string; layout?: string; fields: Array<{ label: string; entity_id: string }>; progress?: { end: number; start: number | null; percent: number | null; details: number[] } } }>;
}
const savedCards = () => (JSON.parse(fs.readFileSync(SETTINGS_FILE, 'utf8')) as { settings: CardFile }).settings;

test('a new card source with one field saves, and the director draws its preview', async ({ page }) => {
  await page.goto('/#/sources/new');
  await page.locator('#name').fill('Delivery');
  await page.getByRole('radio', { name: 'Card' }).check();
  await expect(page.locator('#url')).toHaveCount(0);
  await page.locator('#card-title').fill('Dinner is on the way');
  await page.getByLabel('Label of field 1').fill('PIN');
  await page.getByRole('button', { name: /Choose an entity/ }).click();
  await page.getByRole('combobox', { name: 'Search Home Assistant entities' }).fill('pin');
  await expect(page.getByRole('option', { name: /Delivery PIN/ })).toBeVisible();
  await page.keyboard.press('Enter');
  await expect(page.getByText('Shows 4821')).toBeVisible();
  await page.getByRole('button', { name: 'Save source' }).click();

  await expect(page).toHaveURL(/#\/sources\/delivery$/);
  const preview = page.getByRole('img', { name: /Preview of the saved card/ });
  await expect(preview).toBeVisible();
  await expect.poll(() => preview.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
  const card = savedCards().sources.find((s) => s.id === 'delivery');
  expect(card?.kind).toBe('card');
  expect(card?.card?.fields).toEqual([{ label: 'PIN', entity_id: 'sensor.delivery_pin', attribute: null }]);
});

test('a progress card needs its end field, saves its roles, and the director draws its preview', async ({ page }) => {
  await page.goto('/#/sources/new');
  await page.locator('#name').fill('Washer');
  await page.getByRole('radio', { name: 'Card' }).check();
  await page.locator('#card-title').fill('Laundry');
  await page.locator('#card-layout').selectOption('progress');
  await expect(page.locator('#g-large')).toHaveCount(0);
  await page.getByLabel('Label of field 1').fill('Done');
  await page.getByRole('button', { name: /Choose an entity/ }).click();
  await page.getByRole('combobox', { name: 'Search Home Assistant entities' }).fill('pin');
  await expect(page.getByRole('option', { name: /Delivery PIN/ })).toBeVisible();
  await page.keyboard.press('Enter');
  await expect(page.getByText('Shows 4821')).toBeVisible();
  await page.getByRole('button', { name: 'Save source' }).click();
  await expect(page.locator('#progress-end')).toHaveAttribute('aria-invalid', 'true');

  await page.locator('#progress-end').selectOption({ label: 'Done' });
  await page.getByRole('button', { name: 'Add detail' }).click();
  await page.getByRole('button', { name: 'Save source' }).click();
  await expect(page).toHaveURL(/#\/sources\/washer$/);
  const preview = page.getByRole('img', { name: /Preview of the saved card/ });
  await expect.poll(() => preview.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
  const card = savedCards().sources.find((src) => src.id === 'washer')?.card;
  expect(card?.layout).toBe('progress');
  expect(card?.progress).toEqual({ end: 0, start: null, percent: null, details: [0] });
});

test('a camera stream with an overlay card saves its camera and progress panel to disk', async ({ page }) => {
  await page.goto('/#/sources/new');
  await page.locator('#name').fill('Workshop');
  await page.getByRole('radio', { name: 'Camera entity' }).check();
  await expect(page.locator('#url')).toHaveCount(0);
  await page.getByRole('button', { name: /Pick a camera/ }).click();
  await page.getByRole('combobox', { name: 'Search Home Assistant entities' }).fill('workshop');
  await expect(page.getByRole('option', { name: /Workshop printer camera/ })).toBeVisible();
  await page.keyboard.press('Enter');
  await page.getByRole('switch', { name: 'Progress panel' }).check();
  await expect(page.locator('#card-layout')).toHaveCount(0);  // an overlay is always a progress card
  await expect(page.locator('#g-pic')).toHaveCount(0);  // and the video is its picture
  await page.locator('#card-title').fill('Print');
  await page.getByLabel('Label of field 1').fill('Done');
  await page.getByRole('button', { name: /Choose an entity/ }).click();
  await page.getByRole('combobox', { name: 'Search Home Assistant entities' }).fill('pin');
  await expect(page.getByRole('option', { name: /Delivery PIN/ })).toBeVisible();
  await page.keyboard.press('Enter');
  await expect(page.getByText('Shows 4821')).toBeVisible();
  await page.getByRole('button', { name: 'Save source' }).click();
  await expect(page.locator('#progress-end')).toHaveAttribute('aria-invalid', 'true');

  await page.locator('#progress-end').selectOption({ label: 'Done' });
  await page.getByRole('button', { name: 'Save source' }).click();
  await expect(page).toHaveURL(/#\/sources\/workshop$/);
  const stream = (JSON.parse(fs.readFileSync(SETTINGS_FILE, 'utf8')) as { settings: { sources: Array<Record<string, unknown>> } })
    .settings.sources.find((s) => s.id === 'workshop');
  expect(stream).toMatchObject({ kind: 'stream', camera_entity: 'camera.workshop_printer', crop: null });
  expect(stream).not.toHaveProperty('url');
  expect(stream?.overlay).toMatchObject({ card: { title: 'Print', layout: 'progress', image_entity: null,
    progress: { end: 0, start: null, percent: null, details: [] } } });
});

test('while the card form has unsaved edits the preview says to save', async ({ page }) => {
  await page.goto('/#/sources/delivery');
  await expect(page.getByRole('img', { name: /Preview of the saved card/ })).toBeVisible();
  await page.locator('#card-title').fill('Dinner is here');
  await expect(page.getByText('Save to update the preview.')).toBeVisible();
});

test('map tiles: a key is write-only, and Reset to default restores the default tiles', async ({ page, request }) => {
  await page.goto('/#/settings');
  const url = page.locator('#tile-url');
  const original = await url.inputValue();
  await expect(page.getByText('Add a map key to show maps')).toBeVisible();
  await page.locator('#tile-key').fill('SENTINEL-E2E-KEY');
  await expect(page.getByText('Add a map key to show maps')).toHaveCount(0);
  await url.fill('https://tiles.example.org/{z}/{x}/{y}.png');
  await page.locator('#tile-attr').fill('© Example');
  await page.getByRole('button', { name: 'Save changes' }).click();
  await expect(page.getByText(/Saved at/)).toBeVisible();
  expect(savedCards().map_tiles.url_template).toBe('https://tiles.example.org/{z}/{x}/{y}.png');
  expect(await (await request.get('/api/settings')).text()).not.toContain('SENTINEL-E2E-KEY');
  await expect(page.locator('#tile-key')).toHaveAttribute('placeholder', /Saved/);

  await page.getByRole('button', { name: 'Reset to default' }).click();
  await expect(url).toHaveValue(original);
  await expect(page.getByRole('button', { name: 'Reset to default' })).toBeDisabled();
  await page.getByRole('button', { name: 'Save changes' }).click();
  await expect.poll(() => savedCards().map_tiles.url_template).toBe(original);
  expect(savedCards().map_tiles.api_key).toBe('SENTINEL-E2E-KEY');
});

test('Replay shows a card as it looked during a recorded activation', async ({ page, request }) => {
  // Own setup, so no other spec depends on it: a card plus an ha_state rule that shows it
  // while the delivery status says "On the way" (tests/e2e_server.py seeds last evening's history).
  const current = (await (await request.get('/api/settings')).json()) as {
    settings_version: number; settings: { sources: unknown[]; rules: unknown[] };
  };
  const { settings } = current;
  const saved = await request.put('/api/settings', {
    data: {
      settings_version: current.settings_version,
      settings: {
        ...settings,
        sources: [...settings.sources, {
          id: null, name: 'Replay card', kind: 'card',
          card: {
            title: 'Dinner is on the way', highlight_field: 0, image_entity: 'image.delivery_courier_photo',
            fields: [{ label: 'PIN', entity_id: 'sensor.delivery_pin', attribute: null }],
            map: { tracker_entity: 'device_tracker.delivery_courier' },
          },
        }],
        rules: [...settings.rules, {
          id: null, name: 'Delivery on the way', enabled: true, source_id: 'replay-card', active_hours: null,
          trigger: { type: 'ha_state', entity_id: 'sensor.delivery_status', match: { equals: 'On the way' }, hold_after_min: 5, max_min: null },
        }],
      },
    },
  });
  expect(saved.ok()).toBe(true);

  await page.goto('/#/sources/replay-card');
  await page.getByRole('radio', { name: 'Replay' }).check();
  const moment = page.getByRole('combobox', { name: 'Moment' });
  await expect(moment).toContainText('Delivery on the way');
  const frame = page.getByRole('img', { name: /Replay of the saved card/ });
  await expect(frame).toBeVisible();
  await expect.poll(() => frame.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);

  await page.getByRole('button', { name: 'Next change' }).click();
  await expect(page.getByText('Sat, Dec 5, 7:05 PM')).toBeVisible();
  await expect.poll(() => frame.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth)).toBeGreaterThan(0);

  await page.getByRole('radio', { name: 'Live' }).check();
  await expect(page.getByRole('img', { name: /Preview of the saved card/ })).toBeVisible();
});

// ---- weather rules --------------------------------------------------------------------------

test('a weather rule needs no Home Assistant: it says the rain data is missing, saves, and reads as a summary', async ({ page }) => {
  await page.goto('/#/rules/new');
  await page.locator('#name').fill('Rain soon');
  await page.getByRole('radio', { name: 'Weather' }).check();
  await page.locator('#weather-condition').selectOption({ label: 'Rain expected within…' });
  await expect(page.locator('#weather-within')).toHaveValue('30');
  await expect(page.getByText('No rain data yet.')).toBeVisible();
  await expect(page.getByText('Home Assistant isn’t configured')).toHaveCount(0);
  await expect(page.locator('.readback__text')).toContainText('when rain is expected within 30 min');
  await page.getByRole('button', { name: 'Save rule' }).click();

  await expect(page).toHaveURL(/#\/rules$/);
  const row = page.locator('.rules li').filter({ hasText: 'Rain soon' });
  await expect(row).toContainText('Rain within 30 min');
  expect(saved().rules.find((r) => r.name === 'Rain soon')?.trigger).toEqual({
    type: 'weather', condition: 'rain_within', within_min: 30, hold_after_min: 5, max_min: null,
  });
});

// ---- sports rules ---------------------------------------------------------------------------

test('a Team game is live rule needs a team, then saves it from the League and Team pickers', async ({ page }) => {
  await page.goto('/#/rules/new');
  await page.locator('#name').fill('Hawks game');
  await page.getByRole('radio', { name: 'Team game is live' }).check();

  await page.getByRole('button', { name: 'Save rule' }).click();
  const team = page.getByLabel('Team', { exact: true });
  await expect(team).toHaveAttribute('aria-invalid', 'true');
  await expect(page).toHaveURL(/#\/rules\/new$/);

  await page.getByLabel('League').selectOption('nba');
  await team.selectOption({ label: 'Atlanta Hawks' });
  await expect(page.locator('.readback__text')).toContainText('while Atlanta Hawks’ game is live');
  await page.getByRole('button', { name: 'Save rule' }).click();

  await expect(page).toHaveURL(/#\/rules$/);
  expect(saved().rules.find((r) => r.name === 'Hawks game')?.trigger).toEqual({ type: 'sports', team: 'sports.nba_1' });
});

// ---- calendars ------------------------------------------------------------------------------

test('a saved calendar link is renamed without pasting the link again', async ({ page }) => {
  await page.goto('/#/settings');
  await page.getByRole('button', { name: 'Add a calendar' }).click();
  await page.getByRole('menuitem', { name: /^Link/ }).click();
  await page.getByLabel('Link', { exact: true }).fill('https://cal.example.com/secret.ics');
  await page.getByLabel('Name (optional)').fill('Family');
  await page.getByRole('button', { name: 'Save changes' }).click();
  await expect(page.getByText('cal.example.com · Family')).toBeVisible();

  await page.getByRole('button', { name: 'Rename' }).click();
  await page.getByLabel('Name (optional)').fill('School');
  await expect(page.getByLabel('Link', { exact: true })).toHaveCount(0);
  const put = page.waitForRequest((r) => r.method() === 'PUT' && r.url().endsWith('/api/settings'));
  await page.getByRole('button', { name: 'Save changes' }).click();
  const [link] = (await put).postDataJSON().settings.calendar_sources;
  expect(link).toMatchObject({ kind: 'ics', name: 'School' });
  expect(link).not.toHaveProperty('url');
  await expect(page.getByText('cal.example.com · School')).toBeVisible();
});

test('an agenda rule’s editor names the calendar agenda instead of a Home Assistant entity', async ({ page }) => {
  await page.goto('/#/rules/new');
  await page.getByRole('radio', { name: 'Sensor' }).check();
  await page.getByRole('button', { name: /Pick an entity/ }).click();
  const search = page.getByRole('combobox', { name: 'Search Home Assistant entities' });
  await search.fill('agenda.today');
  await expect(page.getByText('Press Enter to use agenda.today')).toBeVisible();
  await search.press('Enter');

  await expect(page.locator('.k', { hasText: /^Calendar agenda/ })).toBeVisible();
  await expect(page.getByText('Home Assistant entity')).toHaveCount(0);
  await expect(page.locator('.combo__picked')).toHaveCount(0);
  await expect(page.locator('.readback__text')).toContainText('while the calendar agenda is');

  await page.getByRole('button', { name: 'Use an entity instead' }).click();
  await expect(page.getByRole('button', { name: /Pick an entity/ })).toBeVisible();
});
