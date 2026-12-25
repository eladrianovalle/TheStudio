import { defineConfig } from '@playwright/test'

const address = `http://127.0.0.1:${process.env.STUDIO_FIXTURE_PORT}`
const browsers = (process.env.STUDIO_FIXTURE_BROWSERS ?? 'chromium').split(',')

export default defineConfig({
  testMatch: '**/*.spec.js',
  expect: { timeout: 1000 },
  workers: 1,
  use: { baseURL: address },
  projects: browsers.map(browserName => ({ name: browserName, use: { browserName } })),
  webServer: {
    command: 'node server.mjs',
    url: address,
    reuseExistingServer: !process.env.CI,
  },
})
