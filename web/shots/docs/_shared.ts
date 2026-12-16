import { expect, type APIRequestContext, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { DOCS_PORTS, type DocsMode } from '../../playwright.docs-shots.config';

/** Where docs shots land: site/src/assets/screenshots/ (override with DOCS_SHOTS_OUT). */
export const OUT = process.env.DOCS_SHOTS_OUT ?? path.resolve(import.meta.dirname, '../../../site/src/assets/screenshots');

/** The server's clock is frozen at this instant (tests/e2e_server.py FIXED_NOW); freeze the browser to match. */
export const FROZEN_NOW = new Date('2026-12-06T12:00:00-05:00');

export const baseUrl = (mode: DocsMode) => `http://localhost:${DOCS_PORTS[mode]}`;

/** A page on the backend for `mode`, with the clock frozen. Close it when done. */
export async function openPage(
  browser: import('@playwright/test').Browser,
  mode: DocsMode,
  viewport = { width: 1280, height: 820 },
): Promise<Page> {
  const page = await browser.newPage({ baseURL: baseUrl(mode), viewport, deviceScaleFactor: 2 });
  await page.clock.setFixedTime(FROZEN_NOW);
  return page;
}

/** Go to a hash route (`#/rules`) and wait for fonts and network to settle. */
export async function nav(page: Page, hash: string): Promise<void> {
  await page.goto(`/${hash}`);
  await settled(page);
}

/** Get the page into a steady state for a shot: move the pointer to the top-left corner, where nothing is
 *  interactive, so no row or button is left in its hover state by wherever the last click landed; and switch off CSS
 *  transitions, so a button that just enabled or a row that lost hover is not caught halfway between colours. */
export async function parkPointer(page: Page): Promise<void> {
  await page.mouse.move(0, 0);
  await page.addStyleTag({ content: '*, *::before, *::after { transition: none !important; animation: none !important; }' });
}

export async function settled(page: Page): Promise<void> {
  await parkPointer(page);
  await page.evaluate(() => document.fonts.ready);
  await page.waitForLoadState('networkidle');
}

/** Save `<name>.png` into OUT, optionally cropped to the top-left `clip` box. */
export async function shot(page: Page, name: string, clip?: { width: number; height: number }): Promise<string> {
  await parkPointer(page);
  fs.mkdirSync(OUT, { recursive: true });
  const file = path.join(OUT, `${name}.png`);
  await page.screenshot({ path: file, ...(clip ? { clip: { x: 0, y: 0, ...clip } } : {}) });
  return file;
}

interface Settings { sources: unknown[]; rules: unknown[]; [key: string]: unknown }

/** The fresh backend has one rule and the stream source. Add a sound-triggered nursery card and a weekday
 *  schedule, as a household would have, so the dashboard's Up next and the rules list have something to show. */
export async function seedHousehold(request: APIRequestContext, origin: string) {
  const save = async (change: (settings: Settings) => Settings) => {
    const current = await (await request.get('/api/settings')).json();
    const put = await request.put('/api/settings', {
      headers: { Origin: origin },
      data: { settings_version: current.settings_version, settings: change(current.settings) },
    });
    expect(put.ok(), await put.text()).toBe(true);
  };
  // New items go up with a null id; the server names them from their title.
  await save((settings) => ({
    ...settings,
    sources: [...settings.sources, {
      id: null, name: 'Nursery', kind: 'card',
      card: {
        title: 'Nursery', highlight_field: 0, image_entity: null, map: null,
        fields: [
          { label: 'Sound level', entity_id: 'sensor.nursery_room_sound_level', attribute: null },
          { label: 'Temperature', entity_id: 'sensor.nursery_room_temperature', attribute: null },
          { label: 'Lamp', entity_id: 'light.nursery_lamp', attribute: null },
        ],
      },
    }],
  }));
  await save((settings) => ({
    ...settings,
    rules: [...settings.rules,
      {
        id: null, name: 'Nursery noise', enabled: true, source_id: 'nursery',
        trigger: { type: 'ha_state', entity_id: 'binary_sensor.nursery_room_noise', match: { equals: 'on' }, hold_after_min: 5, max_min: null },
        active_hours: { start: '19:00', end: '07:00' },
      },
      {
        id: null, name: 'Weekday mornings', enabled: true, source_id: 'camera',
        trigger: { type: 'schedule', days: ['mon', 'tue', 'wed', 'thu', 'fri'], start: '07:00', end: '08:30' },
        active_hours: null,
      },
    ],
  }));
}

export interface SettingsSnapshot { settings_version: number; settings: Record<string, unknown> }

/** The settings as the backend has them now, to put back when a spec is done. */
export async function snapshotSettings(request: APIRequestContext): Promise<SettingsSnapshot> {
  return (await request.get('/api/settings')).json();
}

/** Put a snapshot back. The wire shape leaves `activities` out while empty, and a save without it keeps the current
 *  ones, so say so explicitly or an activity a spec added would outlive it. */
export async function restoreSettings(request: APIRequestContext, origin: string, snapshot: SettingsSnapshot) {
  const current = await (await request.get('/api/settings')).json();
  const put = await request.put('/api/settings', {
    headers: { Origin: origin },
    data: { settings_version: current.settings_version, settings: { activities: [], ...snapshot.settings } },
  });
  expect(put.ok(), await put.text()).toBe(true);
}
