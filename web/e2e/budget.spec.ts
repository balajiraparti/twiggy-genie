import { expect, test, type Page } from "@playwright/test";

// At R103, Rasmalai (Large) D2556 is ₹148 and Gulab Jamun (Combo) D2563 is ₹223.
const ask = async (p: Page, text: string) => {
  await p.getByLabel("Ask Genie").fill(text);
  await p.getByLabel("Send").click();
};
const openCart = async (p: Page, mobile: boolean) => {
  if (mobile) await p.getByText(/View cart/).click();
};
const closeCart = async (p: Page, mobile: boolean) => {
  if (mobile) await p.getByLabel("Close cart").click();
};
const start = async (p: Page, budget: string) => {
  await p.goto("/#onboard");
  await p.getByRole("spinbutton").fill(budget);
  await p.getByText("Save and start chatting").click();
  await expect(p.getByLabel("Ask Genie")).toBeVisible();
};

test("the order panel adds up to the budget and says why it stops", async ({ page: p }, info) => {
  const mobile = info.project.name === "mobile";
  const panel = p.locator("aside.cart");
  await start(p, "300");
  await ask(p, "add D2556");
  await expect(p.getByText(/Your cart now totals ₹148/)).toBeVisible();
  await openCart(p, mobile);
  await expect(panel.getByText("Limit ₹300 · ₹152 left")).toBeVisible();

  await panel.getByLabel("Increase quantity").click();
  await expect(panel.getByRole("heading", { name: "Total · ₹296" })).toBeVisible();
  await expect(panel.getByText("Limit ₹300 · ₹4 left")).toBeVisible();

  await panel.getByLabel("Increase quantity").click();
  await expect(panel.getByRole("alert")).toHaveText(
    "One more Rasmalai (Large) would make ₹444, above your ₹300 limit. To add more, change your budget in Preferences.",
  );
  await expect(panel.getByRole("heading", { name: "Total · ₹296" })).toBeVisible();
  if (process.env.SHOTS) await p.screenshot({ path: `${process.env.SHOTS}/limit-${info.project.name}.png` });

  await panel.getByLabel("Decrease quantity").click();
  await expect(panel.getByRole("heading", { name: "Total · ₹148" })).toBeVisible();
  await expect(panel.getByRole("alert")).toHaveCount(0);
});

test("a second sweet over budget is refused, and a chat limit shows its sum", async ({ page: p }, info) => {
  const mobile = info.project.name === "mobile";
  const last = p.locator(".botText").last();
  await start(p, "300");
  await ask(p, "add D2556");
  await ask(p, "add D2563");
  await expect(last).toHaveText(/₹223.*₹371, above your ₹300 budget.*₹152 left/);
  await expect(p.getByRole("button", { name: "Yes, confirm" })).toHaveCount(0);
  await openCart(p, mobile);
  await p.locator("aside.cart").getByRole("button", { name: "Clear cart" }).click();
  await closeCart(p, mobile);

  await ask(p, "add D2556 with a 300 limit");
  await expect(last).toHaveText(/Your cart now totals ₹148/);
  await ask(p, "add D2563");
  await expect(last).toHaveText(/₹223.*₹371.*₹300 limit.*₹152 left/);
});

test("the chat remembers this session and offers something new", async ({ page: p }, info) => {
  const mobile = info.project.name === "mobile";
  const choices = p.locator(".choice b");
  const last = p.locator(".botText").last();
  await start(p, "1000");
  await ask(p, "add D2556");
  await expect(last).toHaveText(/Your cart now totals ₹148/);
  await openCart(p, mobile);
  await p.locator("aside.cart").getByLabel("Increase quantity").click();
  await closeCart(p, mobile);

  // The panel's change is what "make it two" starts from.
  await ask(p, "make it two");
  await expect(last).toHaveText(/2 × Rasmalai/);
  await ask(p, "another sweet");
  await expect(choices).toHaveCount(3);
  await expect(choices.filter({ hasText: "Rasmalai" })).toHaveCount(0);

  await ask(p, "preview");
  await p.getByRole("button", { name: "Confirm order" }).click();
  await expect(p.getByText(/Order placed for ₹/)).toBeVisible();
  await ask(p, "what did I order");
  await expect(last).toHaveText(/Rasmalai/);
  await ask(p, "another sweet");
  await expect(choices).toHaveCount(3);
  await expect(choices.filter({ hasText: "Rasmalai" })).toHaveCount(0);
});
