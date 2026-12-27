import { expect, test, type Page } from "@playwright/test";

const ask = async (p: Page, text: string) => {
  await p.getByLabel("Ask Genie").fill(text);
  await p.getByLabel("Send").click();
};
const openCart = async (p: Page, mobile: boolean) => {
  if (mobile) await p.getByText(/View cart/).click();
};
const signIn = async (p: Page, name: string) => {
  await p.goto("/#login");
  await p.getByText("Sign in with Auth0").click();
  await p.getByText(`Continue as ${name}`).click();
};

test("demo account orders, tracks and cancels against the real API", async ({
  page: p,
}, info) => {
  const mobile = info.project.name === "mobile";
  await p.goto("/#login");
  await p.getByText("Continue in demo").click();
  await ask(p, "Find spicy rice under 300");
  const add = p.getByRole("button", { name: "Add", exact: true });
  await expect(add).toHaveCount(3);
  // Each reply keeps a readable trace of its tool calls, folded once the turn ends.
  await p.getByText(/What I did/).first().click();
  await expect(p.getByText(/Searched open restaurants · .+ at .+ · /)).toBeVisible();
  await add.first().click();
  await expect(p.getByText(/Your cart now totals ₹\d+/)).toBeVisible();

  // Activity shows the same turn's tool calls and does not run it again.
  await p.getByRole("link", { name: /Activity/ }).click();
  await expect(p.getByText(/tool_finished: search_restaurants -> ok/)).toHaveCount(1);
  await p.getByRole("link", { name: "Chat", exact: true }).click();

  // An edit made elsewhere wins. The stale edit is refused and the cart refreshes.
  await openCart(p, mobile);
  const { token } = await p.evaluate(
    () => JSON.parse(sessionStorage.getItem("twiggy_genie_session_v1")!).session,
  );
  const headers = { Authorization: `Bearer ${token}` };
  const cart = await (await p.request.get("/api/cart", { headers })).json();
  const outside = await p.request.post("/api/cart/items", {
    headers,
    data: { operation: "clear", expected_version: cart.version },
  });
  expect(outside.ok()).toBe(true);
  await p.getByLabel("Increase quantity").click();
  await expect(p.getByText(/Cart changed externally/).first()).toBeVisible();
  await expect(p.getByText("Your tiffin is empty")).toBeVisible();
  if (mobile) await p.getByLabel("Close cart").click();

  // Choices stay on the latest reply only, so an old list can't be used by mistake.
  await expect(add).toHaveCount(0);
  await ask(p, "Find spicy rice under 300");
  await add.first().click();
  await expect(p.getByText(/Your cart now totals/)).toHaveCount(2);
  await openCart(p, mobile);
  await p.getByRole("button", { name: "Review order in chat" }).click();
  await p.getByRole("button", { name: "Decline" }).click();
  await expect(p.getByText(/I haven't placed the order/)).toBeVisible();
  expect((await (await p.request.get("/api/orders", { headers })).json()).items).toEqual([]);

  await openCart(p, mobile);
  await p.getByRole("button", { name: "Review order in chat" }).click();
  await p.getByRole("button", { name: "Confirm order" }).click();
  await p.getByRole("link", { name: /View & track order/ }).click();
  await expect(p.locator("b[aria-live]")).toHaveText("PLACED");
  await p.reload();
  await p.getByRole("button", { name: "Cancel order" }).click();
  await p.getByRole("button", { name: "Confirm cancellation" }).click();
  await expect(p.locator("b[aria-live]")).toHaveText("CANCELLED");
});

test("a whole order in plain words, without touching a button", async ({ page: p }) => {
  await p.goto("/#login");
  await p.getByText("Continue in demo").click();
  const last = p.locator(".botText").last();
  await ask(p, "I'm craving something spicy under ₹300");
  await expect(last).toHaveText(/My pick is .+ Shall I add the .+\?/);
  await ask(p, "yes");
  await expect(last).toHaveText(/You have 1 × .+ Your cart now totals ₹\d+/);
  await ask(p, "swap it for something less spicy");
  await expect(last).toHaveText(/To replace the .+ Shall I swap it for the .+\?/);
  await ask(p, "yes");
  await expect(last).toHaveText(/I swapped that/);
  await ask(p, "make it two");
  await expect(last).toHaveText(/You have 2 × |above (your ₹\d+ budget|the ₹\d+ limit)/);
  await ask(p, "something nice");
  await expect(last).toHaveText(/\?$/);
  await ask(p, "yes");
  await expect(p.getByText(/Order placed/)).toHaveCount(0);
  await ask(p, "get me 8 schezwan fried rice, you pick the place");
  await expect(last).toHaveText(/Shall I replace it|above (your ₹\d+ budget|the ₹\d+ limit)|have to fit your ₹\d+ budget/);
  await expect(p.getByText(/Order placed/)).toHaveCount(0);
});

test("a large order needs two confirmations", async ({ page: p }, info) => {
  const mobile = info.project.name === "mobile";
  await p.goto("/#onboard");
  await p.getByRole("spinbutton").fill("5000");
  await p.getByText("Save and start chatting").click();
  await ask(p, "order 8 schezwan fried rice for the office");
  await p.getByRole("button", { name: "Add", exact: true }).first().click();
  await expect(p.getByText(/Your cart now totals/)).toBeVisible();
  await openCart(p, mobile);
  await p.getByRole("button", { name: "Review order in chat" }).click();
  await p.getByRole("button", { name: "Confirm order" }).click();
  await expect(p.getByText(/This exceeds ₹2,000/)).toBeVisible();
  await expect(p.getByText(/Order placed/)).toHaveCount(0);
  await p.getByRole("button", { name: "Confirm final total" }).click();
  await expect(p.getByText(/Order placed for ₹/)).toBeVisible();
});

test("signed-in account onboards, grants access, orders and is restored", async ({
  page: p,
}, info) => {
  // Desktop and mobile share one database, so each uses its own diner.
  const mobile = info.project.name === "mobile";
  const me = mobile ? "diner-b" : "diner-a";

  await p.goto("/#login");
  await p.getByText("Sign in with Auth0").click();
  await p.getByText("Decline").click();
  await expect(p.getByRole("alert")).toHaveText(/Access was declined/);

  await signIn(p, me);
  await expect(p.getByText("How do you like to eat?")).toBeVisible();
  await p.getByLabel("Delivery city").selectOption("Mumbai");
  await p.getByRole("button", { name: "Jain", exact: true }).click();
  await p.getByText("Save and start chatting").click();
  await expect(p.getByText("Genie · Mumbai")).toBeVisible();

  await ask(p, "get me a light jain lunch");
  await p.getByRole("link", { name: "Allow access" }).click();
  await p.getByText(`Continue as ${me}`).click();
  await ask(p, "get me a light jain lunch");
  await p.getByRole("button", { name: "Add", exact: true }).first().click();
  await expect(p.getByText(/Your cart now totals/)).toBeVisible();
  await openCart(p, mobile);
  await p.getByRole("button", { name: "Review order in chat" }).click();
  await p.getByRole("button", { name: "Confirm order" }).click();
  await expect(p.getByText(/Order placed for ₹/)).toBeVisible();

  // Signing out hides the account. Signing in again restores its profile and orders.
  await p.goto("/#logout");
  await p.goto("/#orders");
  await expect(p.getByText("Welcome back")).toBeVisible();
  await signIn(p, me);
  await expect(p.getByText("Genie · Mumbai")).toBeVisible();
  await p.goto("/#orders");
  await expect(p.getByRole("link", { name: "Track / view" })).toHaveCount(1);
  await p.goto("/#profile");
  await expect(p.getByRole("button", { name: "Jain", exact: true })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
});
