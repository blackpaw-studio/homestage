import { defineConfig } from 'vitest/config';
import preact from '@preact/preset-vite';

const DIRECTOR = 'http://127.0.0.1:8780';
const PROXIED = ['/api', '/status', '/play-now', '/stop', '/skip-today', '/healthz'];

export default defineConfig({
  plugins: [preact()],
  server: {
    proxy: Object.fromEntries(PROXIED.map((path) => [path, DIRECTOR])),
  },
  test: { environment: 'node', include: ['src/**/*.test.ts'] },
});
