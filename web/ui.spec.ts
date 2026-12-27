import { test, expect, type Page } from "@playwright/test";

const CID = "11111111-1111-1111-1111-111111111111";
const json = (status: number, body: unknown) => ({
  status,
  contentType: "application/json",
  body: JSON.stringify(body),
});

// The smallest server that can start a demo account. Each test supplies /api/chat.
async function server(p: Page) {
  await p.route("**/readyz", (r) => r.fulfill(json(200, { status: "ok" })));
  await p.route("**/api/**", (r) => r.fulfill(json(404, { code: "NOT_FOUND" })));
  await p.route("**/api/auth/session", (r) =>
    r.fulfill(json(200, { authenticated: false, auth0_enabled: false, eval_enabled: true })),
  );
  await p.route("**/api/eval/token", (r) => r.fulfill(json(200, { token: "demo" })));
  await p.route("**/api/profile", (r) =>
    r.fulfill(
      json(200, {
        profile: {
          city: "Bengaluru",
          address: "Bengaluru demo address",
          diet: "jain",
          allergens: ["peanut"],
          budget: 500,
          revision: 1,
        },
      }),
    ),
  );
  await p.route("**/api/conversations", (r) => r.fulfill(json(200, { conversation_id: CID })));
  await p.route(`**/api/conversations/${CID}`, (r) => r.fulfill(json(200, [])));
}

test("without a server Genie says so and never invents a menu", async ({ page: p }) => {
  await p.route("**/readyz", (r) => r.abort());
  await p.route("**/api/**", (r) => r.abort());
  await p.goto("/");
  await p.getByText("Quick lunch").click();
  await p.getByText("Ask Genie").click();
  await p.getByText("Continue in demo").click();
  await expect(p.getByRole("alert")).toHaveText(/server isn't running/);
  await expect(p.getByLabel("Ask Genie")).toHaveCount(0);
});

test("a server with Genie switched off is explained", async ({ page: p }) => {
  await server(p);
  await p.route("**/api/conversations", (r) => r.fulfill(json(503, { code: "GENIE_DISABLED" })));
  await p.goto("/#login");
  await p.getByText("Continue in demo").click();
  await expect(p.getByRole("alert")).toHaveText(/Genie is switched off/);
});

test("the first request survives sign-in, and a lost connection can be retried", async ({
  page: p,
}, info) => {
  await server(p);
  const sent: { message: string; turn_id: string }[] = [];
  await p.route("**/api/chat", (r) => {
    sent.push(r.request().postDataJSON());
    if (sent.length === 1) return r.abort();
    const done = {
      kind: "clarify",
      text: "Would you like something light or something filling?",
      status: "DONE",
    };
    return r.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body: `event: done\ndata: ${JSON.stringify(done)}\n\n`,
    });
  });
  await p.goto("/");
  await p.getByLabel("Describe what you are craving").fill("lunch, nothing heavy");
  await p.getByText("Ask Genie").click();
  await p.getByText("Create demo profile").click();
  await p.getByText("Jain", { exact: true }).click();
  await p.getByText("Save and start chatting").click();
  await expect(p.getByText(/can't reach the kitchen/)).toBeVisible();
  await p.getByRole("button", { name: "Try again" }).click();
  await expect(p.getByText("Would you like something light or something filling?")).toBeVisible();
  // The same turn is repeated, so the server can never act on it twice.
  expect(sent.map((x) => x.message)).toEqual(["lunch, nothing heavy", "lunch, nothing heavy"]);
  expect(sent[0].turn_id).toBe(sent[1].turn_id);
  await expect(p.locator(".bubble")).toHaveCount(1);
  await p.screenshot({ path: info.outputPath("chat.png") });

  await p.locator(".avatar").click();
  await expect(p.getByText("Jain", { exact: true })).toHaveAttribute("aria-pressed", "true");
  await p.getByText("Sign out").click();
  await expect(p.getByText("Sign in", { exact: true })).toBeVisible();
  await p.goBack();
  await expect(p.getByText("Welcome back")).toBeVisible();
});
