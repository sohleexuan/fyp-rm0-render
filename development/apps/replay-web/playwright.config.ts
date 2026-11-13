import { defineConfig } from '@playwright/test';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const webRoot = dirname(fileURLToPath(import.meta.url));
const replayWebBaseURL = process.env.REPLAY_WEB_BASE_URL ?? 'http://127.0.0.1:5173';
if (!['http://127.0.0.1:5173', 'http://127.0.0.1:5174', 'http://127.0.0.1:5175'].includes(replayWebBaseURL)) {
  throw new Error('REPLAY_WEB_BASE_URL must select the dedicated loopback web app on port 5173, 5174 or 5175.');
}
if (replayWebBaseURL === 'http://127.0.0.1:5175' && !process.env.REPLAY_REPORT_DIR) throw new Error('Saved-profile browser checks require an explicit fresh external REPLAY_REPORT_DIR.');
// Browser evidence belongs to the separately authorized external report tree.
const reportRoot = resolve(
  process.env.REPLAY_REPORT_DIR ??
    join(webRoot, '../../../fyp-replay-local/reports/p1-browser'),
);

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  retries: 0,
  workers: 1,
  forbidOnly: Boolean(process.env.CI),
  timeout: 30_000,
  expect: { timeout: 5_000 },
  outputDir: join(reportRoot, 'playwright-artifacts'),
  reporter: [
    ['list'],
    ['html', { outputFolder: join(reportRoot, 'playwright-html'), open: 'never' }],
    ['json', { outputFile: join(reportRoot, 'playwright-results.json') }],
  ],
  use: {
    baseURL: replayWebBaseURL,
    browserName: 'chromium',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
    video: 'off',
  },
  projects: [
    { name: 'desktop-1440', use: { viewport: { width: 1440, height: 900 } } },
    { name: 'tablet-768', use: { viewport: { width: 768, height: 1024 } } },
    { name: 'mobile-360', use: { viewport: { width: 360, height: 800 } } },
  ],
  // The operator starts the authorized memory/PostgreSQL API and Vite processes explicitly.
  // Do not provision databases or auto-launch services from the browser suite.
});
