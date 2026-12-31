import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { GALLERY_DATA_DIR, GALLERY_PORT } from '../playwright.config';

// Its own backend (Living Room Apple TV paired), so it can run beside the serial smoke spec.
const ORIGIN = `http://localhost:${GALLERY_PORT}`;
test.use({ baseURL: ORIGIN });
test.describe.configure({ mode: 'serial' });

interface Settings {
  sources: Array<{ id: string; name?: string; kind?: string; camera_entity?: string; now_playing?: { device_id: string }; card?: Record<string, unknown> }>;
  rules: Array<{
    id: string; name: string; source_id: string; mode?: string;
    trigger: {
      type: string; team?: string; device_id?: string; entity_id?: string; event_types?: string[] | null; show_for_s?: number;
      match?: { any_of?: string[] }; hold_after_min?: number;
    };
  }>;
  activities?: Array<{ id: string; name: string; entity: string }>;
  [key: string]: unknown;
}
const saved = () => (JSON.parse(fs.readFileSync(path.join(GALLERY_DATA_DIR, 'settings.json'), 'utf8')) as { settings: Settings }).settings;

/** Replace the saved settings through the API, as another tab would. */
async function change(request: APIRequestContext, edit: (s: Settings) => Settings) {
  const current = await (await request.get('/api/settings')).json();
  const put = await request.put('/api/settings', {
    headers: { Origin: ORIGIN },
    data: { settings_version: current.settings_version, settings: edit(current.settings) },
  });
  expect(put.ok(), await put.text()).toBe(true);
}

const sheet = (page: Page) => page.getByRole('dialog');
const tile = (page: Page, title: string) => sheet(page).getByRole('button', { name: new RegExp(`^${title}`) });
const add = (page: Page) => sheet(page).getByRole('button', { name: 'Add', exact: true });

test.beforeEach(async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-06T12:00:00-05:00'));
});

test('add Rain from the dashboard sheet and find it on Activities', async ({ page, request }) => {
  await change(request, (s) => ({ ...s, activities: (s.activities ?? []).filter((a) => a.entity !== 'weather.rain') }));
  await page.goto('/');
  await page.getByRole('button', { name: 'Add from gallery' }).click();
  await expect(sheet(page)).toHaveAccessibleName('Add from gallery');
  await tile(page, 'Rain').click();
  await expect(sheet(page)).toHaveAccessibleName('Rain');
  await add(page).click();
  // Back on the grid: the tile has its check and focus is on it.
  await expect(sheet(page)).toHaveAccessibleName('Add from gallery');
  // Only the card was added; the camera rule is still on offer, so the tile has no check.
  await expect(tile(page, 'Rain')).toHaveAccessibleName('Rain');
  await expect(tile(page, 'Rain')).toBeFocused();
  expect(saved().activities?.some((a) => a.entity === 'weather.rain')).toBe(true);

  await page.keyboard.press('Escape');
  await expect(sheet(page)).toHaveCount(0);
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Activities' }).click();
  await expect(page.getByRole('heading', { name: /Rain/ }).first()).toBeVisible();
});

test('My team with the camera switch on adds the score card and the game rule in one save', async ({ page }) => {
  await page.goto('/#/rules');
  await page.getByRole('button', { name: 'Add from gallery' }).click();
  await tile(page, 'My team').click();
  await sheet(page).getByLabel('Team', { exact: true }).selectOption({ index: 1 });
  const camera = sheet(page).getByRole('switch', { name: /Also play the camera while the game is on/ });
  await expect(camera).not.toBeChecked();
  await camera.check();
  await expect(sheet(page).getByLabel('Play', { exact: true })).toBeVisible();
  await add(page).click();
  await expect(sheet(page)).toHaveAccessibleName('Add from gallery');
  await expect(tile(page, 'My team')).toBeFocused();

  const s = saved();
  const team = s.activities?.find((a) => a.entity.startsWith('sports.nba_'));
  expect(team).toBeTruthy();
  expect(s.rules.find((r) => r.trigger.type === 'sports')?.trigger.team).toBe(team?.entity);
});

test('Esc closes the sheet and returns focus to its opener; Tab stays inside; Back returns to the tile', async ({ page }) => {
  await page.goto('/');
  const opener = page.getByRole('button', { name: 'Add from gallery' });
  await opener.click();
  await expect(sheet(page)).toBeVisible();
  const inside = () => page.evaluate(() => document.activeElement?.closest('[role="dialog"]') !== null);
  expect(await inside()).toBe(true);
  for (let i = 0; i < 30; i += 1) {
    await page.keyboard.press(i % 2 ? 'Tab' : 'Shift+Tab');
    expect(await inside()).toBe(true);
  }
  await tile(page, 'Mornings').click();
  await expect(sheet(page)).toHaveAccessibleName('Mornings');
  await sheet(page).getByRole('button', { name: 'Back' }).click();
  await expect(tile(page, 'Mornings')).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(sheet(page)).toHaveCount(0);
  await expect(opener).toBeFocused();
});

test('a press on the backdrop closes the sheet; one inside the panel does not', async ({ page }) => {
  await page.goto('/#/rules');
  await page.getByRole('button', { name: 'Add from gallery' }).click();
  await sheet(page).getByRole('heading', { name: 'Add from gallery' }).click();
  await expect(sheet(page)).toBeVisible();
  await page.mouse.click(8, 8);
  await expect(sheet(page)).toHaveCount(0);
});

test('Now Playing creates its source and rule together, then the pill, then every player has both', async ({ page }) => {
  await page.goto('/#/rules');
  await page.getByRole('button', { name: 'Add from gallery' }).click();
  await tile(page, 'Now Playing').click();
  await expect(sheet(page).getByLabel('Player')).toHaveValue('atv:living-room-apple-tv');
  await add(page).click();
  // Only the source and rule were added; the pill over other scenes is still on offer, so the tile has no check.
  await expect(tile(page, 'Now Playing')).toHaveAccessibleName('Now Playing');

  const s = saved();
  const source = s.sources.find((x) => x.kind === 'now_playing');
  expect(source?.now_playing?.device_id).toBe('living-room-apple-tv');
  expect(s.rules.find((r) => r.trigger.type === 'now_playing')?.source_id).toBe(source?.id);
  expect(s.activities?.some((a) => a.entity.startsWith('now_playing.'))).toBe(false);

  await tile(page, 'Now Playing').click();
  await expect(sheet(page).getByText('You already have a Now Playing rule.', { exact: false })).toBeVisible();
  await add(page).click();
  await expect(tile(page, 'Now Playing')).toHaveAccessibleName('Now Playing Added');
  expect(saved().activities?.some((a) => a.entity.startsWith('now_playing.'))).toBe(true);

  await tile(page, 'Now Playing').click();
  await expect(sheet(page).getByText('Now Playing is already added.')).toBeVisible();
  await expect(add(page)).toHaveCount(0);
});

test('a full list shows the reason and disables Add; closing a deep link sends focus to the page', async ({ page, request }) => {
  await change(request, (s) => ({
    ...s,
    activities: Array.from({ length: 10 }, (_, i) => ({
      id: null, name: `Rain ${i}`, enabled: true, entity: 'weather.rain', template: { type: 'rain', attribute: 'forecast' }, active_when: null,
    })) as unknown as Settings['activities'],
  }));
  await page.goto('/#/gallery');
  await tile(page, 'My team').click();
  await expect(sheet(page).getByText('Activities are full (10). Remove one to add this.')).toBeVisible();
  await expect(add(page)).toBeDisabled();
  await page.keyboard.press('Escape');
  await expect(sheet(page)).toHaveCount(0);
  await expect(page).toHaveURL(/#\/$/);
  expect(await page.evaluate(() => document.activeElement?.tagName)).toBe('MAIN');
});

/** Pick `name` in the entity picker labelled `label` on a gallery topic page. */
async function pickEntity(page: Page, label: string, search: string, name: RegExp) {
  await sheet(page).getByRole('button', { name: new RegExp(`^${label}`) }).click();
  await page.getByRole('combobox', { name: 'Search Home Assistant entities' }).fill(search);
  await page.getByRole('option', { name }).click();
}

test('Doorbell adds the camera as a source and a pop-up rule at the top of the rules', async ({ page }) => {
  await page.goto('/#/rules');
  await page.getByRole('button', { name: 'Add from gallery' }).click();
  await tile(page, 'Doorbell').click();
  await expect(add(page)).toBeDisabled();
  await pickEntity(page, 'Camera', 'front door', /Front door camera/);
  await pickEntity(page, 'Doorbell', 'ring', /Front door ring/);
  await add(page).click();
  await expect(sheet(page)).toHaveAccessibleName('Add from gallery');

  const s = saved();
  const stream = s.sources.find((x) => x.camera_entity === 'camera.front_door');
  expect(stream).toBeTruthy();
  expect(s.rules[0]).toMatchObject({
    name: 'Front door ring', source_id: stream?.id,
    trigger: { type: 'ha_event', entity_id: 'binary_sensor.front_door_ring', event_types: null, show_for_s: 30 },
  });
  // Repeatable: the tile never shows as added.
  await expect(tile(page, 'Doorbell')).toHaveAccessibleName('Doorbell');
});

test('an HA event rule can be edited: pick its event types and change how long it shows', async ({ page, request }) => {
  await change(request, (s) => ({
    ...s,
    rules: [{
      id: null, name: 'Smart detection', enabled: true, source_id: s.sources[0]?.id ?? '', active_hours: null,
      trigger: { type: 'ha_event', entity_id: 'event.front_door_detection', event_types: null, show_for_s: 30 },
    } as unknown as Settings['rules'][number], ...s.rules],
  }));
  const id = saved().rules.find((r) => r.name === 'Smart detection')?.id ?? '';
  await page.goto(`/#/rules/${id}`);
  await expect(page.getByRole('radio', { name: 'HA event' })).toBeChecked();
  await expect(page.getByText('Any type', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Add person' }).click();
  await page.getByLabel('Show for').fill('45');
  await page.getByRole('button', { name: 'Save rule' }).click();
  await expect(page.getByText(/Saved/)).toBeVisible();

  expect(saved().rules.find((r) => r.id === id)?.trigger).toMatchObject({ event_types: ['person'], show_for_s: 45 });
  await page.goto('/#/rules');
  await expect(page.getByText('Front door smart detection: person, 45 s')).toBeVisible();
});

/** The entity picker labelled `label` on a topic page: its name carries the pick. */
const picker = (page: Page, label: string) => sheet(page).getByRole('button', { name: new RegExp(`^${label} `) });

test('Delivery prefills its roles from the status entity, keeps a hand pick, and adds a card with a takeover rule', async ({ page }) => {
  await page.goto('/#/rules');
  await page.getByRole('button', { name: 'Add from gallery' }).click();
  await tile(page, 'Delivery').click();
  await expect(add(page)).toBeDisabled();
  await pickEntity(page, 'Order status', 'food order', /Food order status/);
  await expect(picker(page, 'Arrives')).toHaveAccessibleName(/Food ETA/);
  await expect(picker(page, 'From')).toHaveAccessibleName(/Food restaurant/);
  await expect(picker(page, 'PIN')).toHaveAccessibleName(/Food dropoff PIN/);
  await expect(picker(page, 'Courier location')).toHaveAccessibleName(/Food courier/);
  await expect(sheet(page).getByRole('heading', { name: 'Optional' })).toBeVisible();
  const states = sheet(page).getByRole('group', { name: 'Plays while it’s' });
  await expect(states.getByRole('button', { name: /^Remove / })).toHaveCount(4);

  // A hand pick survives a new status entity; what the old one prefilled gives way to the new one's siblings.
  await pickEntity(page, 'PIN', 'delivery pin', /Delivery PIN/);
  await pickEntity(page, 'Order status', 'delivery status', /Delivery status/);
  await expect(picker(page, 'Courier location')).toHaveAccessibleName(/Delivery courier/);
  await expect(picker(page, 'Arrives')).toHaveAccessibleName(/^Arrives Pick an arrival time sensor/);
  await pickEntity(page, 'Order status', 'food order', /Food order status/);
  await expect(picker(page, 'Arrives')).toHaveAccessibleName(/Food ETA/);
  await expect(picker(page, 'Courier location')).toHaveAccessibleName(/Food courier/);
  await expect(picker(page, 'PIN')).toHaveAccessibleName(/Delivery PIN/);
  await add(page).click();
  await expect(sheet(page)).toHaveAccessibleName('Add from gallery');

  const s = saved();
  const source = s.sources.find((x) => x.kind === 'card' && x.name === 'Food');
  expect(source?.card).toMatchObject({
    title: 'Food', layout: 'delivery', image_entity: null, map: { tracker_entity: 'device_tracker.food_courier' },
    delivery: { roles: { status: 0, eta: 1, origin: 2, pin: 3 } },
  });
  expect((source?.card?.fields as Array<{ entity_id: string }>).map((f) => f.entity_id))
    .toEqual(['sensor.food_order_status', 'sensor.food_eta', 'sensor.food_restaurant', 'sensor.delivery_pin']);
  const at = s.rules.findIndex((r) => r.source_id === source?.id);
  expect(s.rules.slice(0, at).every((r) => r.trigger.type === 'ha_event')).toBe(true);
  expect(s.rules[at]).toMatchObject({
    trigger: { type: 'ha_state', entity_id: 'sensor.food_order_status', hold_after_min: 5,
      match: { any_of: ['picking_up_order', 'out_for_delivery', 'arriving_soon', 'dropoff_arrived'] } },
  });
  expect(s.rules[at]?.mode ?? 'takeover').toBe('takeover');
});

test('Progress prefills its roles and adds a card with a rotating rule at the end of the list', async ({ page }) => {
  await page.goto('/#/rules');
  await page.getByRole('button', { name: 'Add from gallery' }).click();
  await tile(page, 'Progress').click();
  await pickEntity(page, 'Status', 'printer print status', /Printer print status/);
  await expect(picker(page, 'Ends')).toHaveAccessibleName(/Printer end time/);
  await expect(picker(page, 'Started')).toHaveAccessibleName(/Printer start time/);
  await expect(picker(page, 'Progress')).toHaveAccessibleName(/Printer print progress/);
  await expect(picker(page, 'Detail 1')).toHaveAccessibleName(/Printer task name/);
  await expect(picker(page, 'Detail 2')).toHaveAccessibleName(/Printer current stage/);
  await expect(picker(page, 'Backdrop')).toHaveAccessibleName(/Printer camera/);
  await sheet(page).getByRole('button', { name: 'Clear Detail 2' }).click();
  await expect(picker(page, 'Detail 2')).toHaveAccessibleName(/^Detail 2 Pick a detail/);
  await add(page).click();
  await expect(sheet(page)).toHaveAccessibleName('Add from gallery');

  const s = saved();
  const source = s.sources.find((x) => x.kind === 'card' && x.name === 'Printer');
  expect(source?.card).toMatchObject({
    title: 'Printer', layout: 'progress', image_entity: 'camera.printer_camera',
    progress: { end: 0, start: 1, percent: 2, details: [3] },
  });
  expect(s.rules.at(-1)).toMatchObject({
    source_id: source?.id, mode: 'rotate',
    trigger: { type: 'ha_state', entity_id: 'sensor.printer_print_status', match: { any_of: ['prepare', 'running', 'pause', 'printing', 'run'] } },
  });
});

test('the rule editor shows the delivery rule’s states as chips and saves an edit to them', async ({ page }) => {
  const rule = saved().rules.find((r) => r.trigger.entity_id === 'sensor.food_order_status');
  expect(rule).toBeTruthy();
  await page.goto(`/#/rules/${rule?.id ?? ''}`);
  await expect(page.getByRole('radio', { name: 'One of' })).toBeChecked();
  const states = page.getByRole('group', { name: 'Matches when it’s' });
  await expect(states.getByRole('button', { name: /^Remove / })).toHaveCount(4);
  // Removing a chip hands focus to the next one, and the last one's to the one before it.
  await states.getByRole('button', { name: 'Remove picking_up_order' }).click();
  await expect(states.getByRole('button', { name: 'Remove out_for_delivery' })).toBeFocused();
  await states.getByRole('button', { name: 'Remove dropoff_arrived' }).click();
  await expect(states.getByRole('button', { name: 'Remove arriving_soon' })).toBeFocused();
  await states.getByRole('textbox', { name: 'Add a state' }).fill('dropoff_arrived');
  await page.keyboard.press('Enter');
  await page.getByRole('button', { name: 'Save rule' }).click();
  await expect(page.getByText(/Saved/)).toBeVisible();
  expect(saved().rules.find((r) => r.id === rule?.id)?.trigger.match)
    .toEqual({ any_of: ['out_for_delivery', 'arriving_soon', 'dropoff_arrived'] });
});

test('Morning briefing adds its card and daily rule, and turns off the agenda rule when asked', async ({ page, request }) => {
  await change(request, (s) => ({
    ...s,
    sources: [...s.sources, {
      id: null, name: 'Agenda', kind: 'card',
      card: { title: 'Up Next', fields: [], highlight_field: null, image_entity: null, map: null, layout: 'agenda' },
    } as unknown as Settings['sources'][number]],
  }));
  const agenda = saved().sources.find((x) => x.card?.layout === 'agenda')?.id ?? '';
  await change(request, (s) => ({
    ...s,
    rules: [...s.rules, {
      id: null, name: 'Agenda', enabled: true, source_id: agenda, active_hours: null, mode: 'rotate',
      trigger: { type: 'ha_state', entity_id: 'agenda.today', match: { above: 0 }, hold_after_min: 0, max_min: null },
    } as unknown as Settings['rules'][number]],
  }));

  await page.goto('/#/gallery');
  await tile(page, 'Morning briefing').click();
  await expect(sheet(page).getByLabel('From')).toHaveValue('07:00');
  await expect(sheet(page).getByLabel('Until')).toHaveValue('10:00');
  await sheet(page).getByLabel('Temperature').selectOption('celsius');
  await expect(sheet(page).getByRole('link', { name: 'Open-Meteo.com' })).toHaveAttribute('href', 'https://open-meteo.com/');
  await pickEntity(page, 'Home item 1', 'food order', /Food order status/);
  const off = sheet(page).getByRole('switch', { name: 'Turn off the agenda rule' });
  await expect(off).not.toBeChecked();
  await off.check();
  await add(page).click();
  await expect(tile(page, 'Morning briefing')).toHaveAccessibleName('Morning briefing Added');

  const s = saved();
  const source = s.sources.find((x) => x.card?.layout === 'briefing');
  expect(source?.card?.briefing).toEqual({ temperature_unit: 'celsius', items: [{ entity_id: 'sensor.food_order_status', label: 'Food order status' }] });
  expect(s.rules.find((r) => r.source_id === source?.id)).toMatchObject({
    mode: 'rotate', trigger: { type: 'schedule', days: ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'], start: '07:00', end: '10:00' },
  });
  expect(s.rules.find((r) => r.source_id === agenda)).toMatchObject({ enabled: false });
  expect(s.sources.some((x) => x.id === agenda)).toBe(true);

  await page.goto(`/#/sources/${source?.id}`);
  await expect(page.getByRole('region', { name: 'Weather' }).getByRole('link', { name: 'Open-Meteo.com' }))
    .toHaveAttribute('href', 'https://open-meteo.com/');
});
