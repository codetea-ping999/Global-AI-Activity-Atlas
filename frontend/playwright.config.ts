import { defineConfig, devices } from "@playwright/test";

const frontend = "http://127.0.0.1:4381";
const fixture = "http://127.0.0.1:4382";

export default defineConfig({
  testDir: "./test",
  forbidOnly: !!process.env.CI,
  workers: 1,
  use: { baseURL: frontend, trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: devices["Desktop Chrome"] }],
  webServer: [
    {
      command: "node test/fixture-api.mjs",
      url: `${fixture}/health`,
      timeout: 15_000,
      reuseExistingServer: false,
    },
    {
      command: "npm run start -- --hostname 127.0.0.1 --port 4381",
      url: `${frontend}/en`,
      env: { ATLAS_API_BASE_URL: fixture, ATLAS_PROFILES_ENABLED: "1" },
      timeout: 30_000,
      reuseExistingServer: false,
    },
  ],
});
