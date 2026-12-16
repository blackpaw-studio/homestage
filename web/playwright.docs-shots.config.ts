import { defineConfig } from '@playwright/test';
import path from 'node:path';

/** Config for `npm run shots:docs` (screenshots for the docs site): the e2e fake backends, re-addressed by
 *  scripts/readme-ui-server.py so no private LAN address shows, one per receiver mode, on ports of their own
 *  (the e2e suite uses 8793–8803 and the README shots 8893/8895) with their own data dirs. Run on this machine's
 *  Chromium so text renders in macOS fonts; site/scripts/screenshots.sh is the entry point.
 *  Specs live in shots/docs/ (one file per tutorial) and name their backend by DOCS_MODES key. */
export const DOCS_PORTS = {
  unconfigured: 8903,
  configured: 8904,
  appleTv: 8905,
  haPlayer: 8906,
  household: 8907,
} as const;
export type DocsMode = keyof typeof DOCS_PORTS;

const REPO = path.resolve(import.meta.dirname, '..');
const DOCS_MODES: Record<DocsMode, { receiver: string; flags: string }> = {
  unconfigured: { receiver: 'unconfigured', flags: '' },
  configured: { receiver: 'configured', flags: '' },
  appleTv: { receiver: 'configured', flags: '--seed-apple-tv' },
  haPlayer: { receiver: 'configured', flags: '--seed-ha-player' },
  household: { receiver: 'configured', flags: '' }, // seeded with a few rules over the API (seedHousehold)
};

const backend = (mode: DocsMode) => {
  const port = DOCS_PORTS[mode];
  const dataDir = path.join(import.meta.dirname, `.docs-shots-data-${mode}`);
  const { receiver, flags } = DOCS_MODES[mode];
  return {
    command: `uv run --frozen python scripts/readme-ui-server.py --web-root web/dist --data-dir ${dataDir} --port ${port} --receiver ${receiver} ${flags}`.trim(),
    cwd: REPO,
    url: `http://localhost:${port}/healthz`,
    reuseExistingServer: false,
    timeout: 60_000,
  };
};

export default defineConfig({
  testDir: './shots/docs',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list']],
  use: { viewport: { width: 1280, height: 820 }, deviceScaleFactor: 2 },
  webServer: (Object.keys(DOCS_PORTS) as DocsMode[]).map(backend),
});
