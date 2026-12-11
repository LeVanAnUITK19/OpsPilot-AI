import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests',
  forbidOnly: Boolean(process.env.CI),
  use: {
    baseURL: process.env.OPSPILOT_BASE_URL ?? 'http://127.0.0.1:8080',
    channel: process.env.OPSPILOT_BROWSER_CHANNEL,
    trace: 'retain-on-failure',
  },
});
