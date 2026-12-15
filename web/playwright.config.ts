import { defineConfig } from '@playwright/test';
import path from 'node:path';

const PORT = 8793;
/** A second backend that starts with no receiver, for the setup wizard spec. */
export const SETUP_PORT = 8795;
/** A third backend with a fake Apple TV, so the Now Playing spec has its own settings file. */
export const NP_PORT = 8797;
const REPO = path.resolve(import.meta.dirname, '..');
export const E2E_DATA_DIR = path.join(import.meta.dirname, '.e2e-data');
const SETUP_DATA_DIR = path.join(import.meta.dirname, '.e2e-data-setup');
export const NP_DATA_DIR = path.join(import.meta.dirname, '.e2e-data-np');
/** A fourth with Living Room Apple TV already paired and two apps reported, for the App icons spec. */
export const ICONS_PORT = 8799;
export const ICONS_DATA_DIR = path.join(import.meta.dirname, '.e2e-data-icons');
/** A fifth with an HA media player playing (Kitchen Speaker), for the HA Now Playing spec. */
export const HA_NP_PORT = 8801;
export const HA_NP_DATA_DIR = path.join(import.meta.dirname, '.e2e-data-ha-np');

/** A sixth, with Living Room Apple TV paired, for the setup gallery spec (its own settings file, so it can run beside smoke). */
export const GALLERY_PORT = 8803;
export const GALLERY_DATA_DIR = path.join(import.meta.dirname, '.e2e-data-gallery');

const backend = (port: number, dataDir: string, receiver: string, extra = '') => ({
  command: `uv run --frozen python -m tests.e2e_server --web-root web/dist --data-dir ${dataDir} --port ${port} --receiver ${receiver}${extra}`,
  cwd: REPO,
  url: `http://localhost:${port}/healthz`,
  reuseExistingServer: false,
  timeout: 60_000,
});

export default defineConfig({
  testDir: './e2e',
  // The specs share one backend (and one settings file), so they run in order.
  fullyParallel: false,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: `http://localhost:${PORT}`,
    viewport: { width: 1440, height: 900 },
  },
  webServer: [
    backend(PORT, E2E_DATA_DIR, 'configured'),
    backend(SETUP_PORT, SETUP_DATA_DIR, 'unconfigured'),
    backend(NP_PORT, NP_DATA_DIR, 'configured'),
    backend(ICONS_PORT, ICONS_DATA_DIR, 'configured', ' --seed-apple-tv'),
    backend(HA_NP_PORT, HA_NP_DATA_DIR, 'configured', ' --seed-ha-player'),
    backend(GALLERY_PORT, GALLERY_DATA_DIR, 'configured', ' --seed-apple-tv'),
  ],
});
