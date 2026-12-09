import { defineConfig } from '@playwright/test';
import path from 'node:path';

/** Config for `npm run shots` (README screenshots), run on this machine's own Chromium so the text renders in
 *  macOS fonts (the package script unsets PW_TEST_CONNECT_*, which would send it to the Linux remote server): the e2e fake backends, re-addressed by
 *  scripts/readme-ui-server.py, on their own ports and data dirs so a normal e2e run is unaffected. */
export const SHOTS_PORT = 8893;
export const SHOTS_SETUP_PORT = 8895;
const REPO = path.resolve(import.meta.dirname, '..');
const dataDir = (name: string) => path.join(import.meta.dirname, name);

const backend = (port: number, name: string, receiver: string) => ({
  command: `uv run --frozen python scripts/readme-ui-server.py --web-root web/dist --data-dir ${dataDir(name)} --port ${port} --receiver ${receiver}`,
  cwd: REPO,
  url: `http://localhost:${port}/healthz`,
  reuseExistingServer: false,
  timeout: 60_000,
});

export default defineConfig({
  testDir: './shots',
  fullyParallel: false,
  retries: 0,
  reporter: [['list']],
  use: { baseURL: `http://localhost:${SHOTS_PORT}`, viewport: { width: 1280, height: 820 }, deviceScaleFactor: 2 },
  webServer: [
    backend(SHOTS_PORT, '.shots-data', 'configured'),
    backend(SHOTS_SETUP_PORT, '.shots-data-setup', 'unconfigured'),
  ],
});
