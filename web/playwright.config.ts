import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "./tests",
  workers: 1,
  timeout: 60000,
  expect: { timeout: 8000 },
  use: {
    baseURL: process.env.E2E_URL || "http://127.0.0.1:18766",
    locale: "ru-RU",
    launchOptions: { executablePath: process.env.CHROMIUM_PATH },
    trace: "off",
    screenshot: "off",
    video: "off",
  },
});
