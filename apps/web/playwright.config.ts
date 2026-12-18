import { defineConfig } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

export default defineConfig({
  testDir: './tests',
  testMatch: '**/*.spec.ts',
  timeout: 90_000,
  expect: {timeout: 30_000},
  workers: 1,
  use: {
    baseURL: 'http://127.0.0.1:3000',
    browserName: 'chromium',
    launchOptions: {executablePath: process.env.CHROMIUM_PATH || undefined},
  },
  webServer: {
    command: 'node scripts/dev.mjs',
    cwd: '../..',
    url: 'http://127.0.0.1:3000',
    timeout: 150_000,
    env: {
      FAULTLENS_DB: join(tmpdir(), 'faultlens-' + randomUUID() + '.sqlite3'),
      FAULTLENS_MODEL_KEY: '',
      FAULTLENS_RUNNER: 'local',
      NEXT_PUBLIC_API_MODE: 'http',
      NEXT_PUBLIC_API_BASE_URL: 'http://127.0.0.1:8000/api/v1',
    }
  }
});
