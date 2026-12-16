import { expect, test, type Page } from '@playwright/test';
import { nav, openPage, settled, shot } from './_shared';

// Shots for tutorial 3, Camera pop-up. Everything runs on the `configured` backend, whose fake Home Assistant has
// camera.front_door, binary_sensor.front_door_ring and event.front_door_detection (tests/e2e_server.py ENTITIES).
test.describe.configure({ mode: 'serial' });

/** Freeze CSS transitions so a shot never catches a toggle or tile halfway between states. */
async function snap(page: Page, name: string, clip?: { width: number; height: number }) {
  await page.addStyleTag({ content: '*, *::before, *::after { transition: none !important; animation: none !important; }' });
  await shot(page, name, clip);
}

const TALL = { width: 1280, height: 1000 };
const sheet = (page: Page) => page.getByRole('dialog');
const tile = (page: Page, title: string) => sheet(page).getByRole('button', { name: new RegExp(`^${title}`) });
const entityPick = (page: Page) => page.getByRole('combobox', { name: 'Search Home Assistant entities' });

/** Pick `name` in the entity picker labelled `label` on a gallery topic page. */
async function pickEntity(page: Page, label: string, search: string, name: RegExp) {
  await sheet(page).getByRole('button', { name: new RegExp(`^${label}`) }).click();
  await entityPick(page).fill(search);
  await page.getByRole('option', { name }).click();
}

test('stream URL: the source editor tells RTSP from HLS', async ({ browser }) => {
  const page = await openPage(browser, 'configured', { width: 1280, height: 820 });
  await nav(page, '#/sources/new');
  await page.locator('#name').fill('Driveway');
  await page.locator('#url').fill('rtsp://192.0.2.40:554/stream1');
  await expect(page.locator('.url-kind')).toHaveText('RTSP · TCP');
  await snap(page, 't03-source-stream-url');
  await page.close();
});

test('camera entity: a new source from a Home Assistant camera', async ({ browser }) => {
  const page = await openPage(browser, 'configured', { width: 1280, height: 820 });
  await nav(page, '#/sources/new');
  await page.locator('#name').fill('Workshop');
  await page.getByRole('radio', { name: 'Camera entity' }).check();
  await page.getByRole('button', { name: /Pick a camera/ }).click();
  await entityPick(page).fill('workshop');
  await expect(page.getByRole('option', { name: /Workshop printer camera/ })).toBeVisible();
  await page.keyboard.press('Enter');
  await expect(page.getByText('Any Home Assistant camera, pulled through Home Assistant.')).toBeVisible();
  await snap(page, 't03-source-camera-entity');
  await page.close();
});

test('crop: the saved HLS source with its crop square and the HomeView preview', async ({ browser }) => {
  const page = await openPage(browser, 'configured', TALL);
  await nav(page, '#/sources/camera');
  await expect(page.locator('.sq')).toBeVisible();
  await expect(page.getByRole('img', { name: 'What the HomeView will show' })).toBeVisible();
  // Scroll the Picture group to just under the sticky header.
  await page.evaluate(() => window.scrollTo(0, (document.querySelector('#g-picture')?.getBoundingClientRect().top ?? 0) + window.scrollY - 110));
  await settled(page);
  await snap(page, 't03-crop');
  await page.close();
});

test('gallery: the Doorbell topic, then the pop-up rule it adds', async ({ browser }) => {
  const page = await openPage(browser, 'configured', { width: 1280, height: 780 });
  await nav(page, '#/rules');
  await page.getByRole('button', { name: 'Add from gallery' }).click();
  await tile(page, 'Doorbell').click();
  await pickEntity(page, 'Camera', 'front door', /Front door camera/);
  await pickEntity(page, 'Doorbell', 'ring', /Front door ring/);
  await expect(sheet(page).getByRole('button', { name: 'Add', exact: true })).toBeEnabled();
  await snap(page, 't03-gallery-doorbell');
  await sheet(page).getByRole('button', { name: 'Add', exact: true }).click();
  await expect(sheet(page)).toHaveAccessibleName('Add from gallery');
  await page.keyboard.press('Escape');
  await expect(sheet(page)).toHaveCount(0);
  await page.close();
});

test('rules: the pop-up sits at the top, and its editor shows the event types and the camera preview', async ({ browser }) => {
  const page = await openPage(browser, 'configured', { width: 1280, height: 1100 });
  // A second pop-up from the same camera, on the person-detection event entity, as the gallery adds it.
  await nav(page, '#/rules');
  await page.getByRole('button', { name: 'Add from gallery' }).click();
  await tile(page, 'Someone at the camera').click();
  await pickEntity(page, 'Camera', 'front door', /Front door camera/);
  await pickEntity(page, 'Detection', 'detection', /Front door smart detection/);
  await sheet(page).getByRole('button', { name: 'Add', exact: true }).click();
  await expect(sheet(page)).toHaveAccessibleName('Add from gallery');
  await page.keyboard.press('Escape');
  await expect(sheet(page)).toHaveCount(0);

  const titles = page.locator('.rules .row__title');
  await expect(titles.first()).toHaveText('Front door smart detection');
  await expect(page.getByText('Front door smart detection: person, 30 s')).toBeVisible();
  await settled(page);
  await snap(page, 't03-rules-popup', { width: 1280, height: 640 });

  // The editor for a pop-up on the HLS source, whose picture the fake backend can draw (it has no camera snapshots).
  await nav(page, '#/rules/new');
  await page.locator('#name').fill('Person at the door');
  await page.locator('#source').selectOption({ label: 'Camera' });
  await page.getByRole('radio', { name: 'HA event' }).check();
  await page.getByRole('button', { name: /Pick a doorbell or detection/ }).click();
  await entityPick(page).fill('detection');
  await page.getByRole('option', { name: /Front door smart detection/ }).click();
  await page.getByRole('button', { name: 'Add person' }).click();
  await expect(page.locator('.chip', { hasText: 'person' })).toBeVisible();
  await expect(page.getByRole('img', { name: /at its saved crop/ })).toBeVisible();
  await expect(page.locator('.preview.skeleton')).toHaveCount(0);
  await settled(page);
  await snap(page, 't03-rule-event');
  await page.close();
});
