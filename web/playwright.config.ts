import { defineConfig } from "@playwright/test";
export default defineConfig({
  testIgnore: "e2e/**",
  webServer: {
    command: "npm run dev -- --host 127.0.0.1 --port 5176 --strictPort --bypass-lock",
    url: "http://127.0.0.1:5176",
  },
  use: {
    baseURL: "http://127.0.0.1:5176",
    launchOptions: { executablePath: process.env.BROWSER_PATH || undefined },
  },
  projects: [
    { name: "desktop", use: { viewport: { width: 1440, height: 900 } } },
    { name: "mobile", use: { viewport: { width: 390, height: 844 } } },
  ],
});
