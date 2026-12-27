import { defineConfig } from "@playwright/test";

// The real API, database, agent and MCP tools. Only the two outside services are local
// stand-ins: a sign-in provider and a scripted model. Needs a disposable database.
const python = process.env.PYTHON || "python";
const origin = "http://localhost:8010";
if (!process.env.E2E_DATABASE_URL)
  throw new Error("Set E2E_DATABASE_URL to a disposable, initialized and seeded database");

export default defineConfig({
  testDir: "e2e",
  workers: 1,
  timeout: 60_000,
  expect: { timeout: 15_000 },
  webServer: [
    {
      command: `${python} -m evals.scripted_model --port 8099`,
      port: 8099,
      cwd: "..",
    },
    {
      command: `${python} -m backend.tests.mock_oidc --port 8098`,
      port: 8098,
      cwd: "..",
    },
    {
      command: `${python} -m backend.tests.mock_supabase --port 8097`,
      port: 8097,
      cwd: "..",
    },
    {
      command: `${python} -m uvicorn backend.main:app --host 127.0.0.1 --port 8010`,
      url: "http://127.0.0.1:8010/readyz",
      cwd: "..",
      timeout: 120_000,
      env: {
        DATABASE_URL: process.env.E2E_DATABASE_URL,
        APP_ORIGIN: origin,
        MCP_RESOURCE: `${origin}/mcp`,
        ENABLE_EVAL_TOKENS: "true",
        // Browser tests never call the public map service.
        GEOCODE_ADDRESSES: "false",
        MONGODB_URI: "",
        RESTAURANT_CLOCK: "19:00",
        ENABLE_GENIE: "true",
        GENIE_PROVIDERS: "groq",
        GROQ_API_URL: "http://127.0.0.1:8099/",
        GROQ_API_KEY: "scripted",
        GROQ_MODEL: "scripted-fixture",
        GENIE_OFFLINE_EMBEDDINGS: "true",
        ALLOW_HTTP_OIDC: "true",
        AUTH0_ISSUER: "http://127.0.0.1:8098",
        AUTH0_CLIENT_ID: "local-client",
        AUTH0_CLIENT_SECRET: "local-secret",
        AUTH0_CALLBACK_URL: `${origin}/api/auth/callback`,
        SESSION_SECRET: "local-browser-tests-only",
        SUPABASE_URL: "http://127.0.0.1:8097",
        SUPABASE_PUBLISHABLE_KEY: "sb_publishable_local",
      },
    },
  ],
  use: {
    baseURL: origin,
    trace: "retain-on-failure",
    launchOptions: { executablePath: process.env.BROWSER_PATH || undefined },
  },
  projects: [
    { name: "desktop", use: { viewport: { width: 1440, height: 900 } } },
    { name: "mobile", use: { viewport: { width: 390, height: 844 } } },
  ],
});
