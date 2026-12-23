import { test, expect } from "@playwright/test";
test("start, save preferences and manage demo consent", async ({
  page: p,
}, info) => {
  await p.goto("/");
  await p.evaluate(() => document.fonts.ready);
  await p.screenshot({ path: info.outputPath("home.png") });
  await p.getByText("Quick lunch").click();
  await expect(p.getByRole("textbox")).toHaveValue("Quick lunch");
  await p.getByText("Ask Genie").click();
  await p.getByText("Create demo profile").click();
  await p.getByText("Jain", { exact: true }).click();
  await p.getByText("Save and start chatting").click();
  await p.locator(".avatar").click();
  await expect(p.getByText("Jain", { exact: true })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await p.getByText("Connected apps").click();
  await p.getByText("Disconnect", { exact: true }).click();
  await p.getByText("Connect", { exact: true }).click();
  await p.getByText("Allow access").click();
  await expect(p.getByText("Disconnect", { exact: true })).toBeVisible();
});
test("search, inspect, edit cart and inspect activity", async ({
  page: p,
}, info) => {
  await p.goto("/");
  await p.getByText("Ask Genie").click();
  await p.getByText("Continue in demo").click();
  await p.locator(".pick summary").first().click();
  await p.getByRole("button", { name: "Add", exact: true }).first().click();
  await p.screenshot({ path: info.outputPath("chat.png") });
  if (info.project.name === "mobile") await p.getByText(/View cart/).click();
  await p.getByLabel("Increase quantity").click();
  await p.getByText("Allow ₹572", { exact: true }).click();
  await p.getByText("Activity", { exact: true }).click();
  await expect(p.getByText("add_to_cart")).toHaveCount(2);
  await p.getByText("Chat", { exact: true }).click();
  await p.getByLabel("Ask Genie").fill("Chinese food, allergic to soy");
  await p.getByLabel("Send").click();
  await p.getByText("View other cuisines").click();
  await p.getByText("View menu").first().click();
  await expect(p.getByLabel("Search menu")).toBeVisible();
});
for (const large of [true, false])
  test(
    large ? "extra approval and delivery" : "review, edit and cancel",
    async ({ page: p }, info) => {
      await p.clock.install();
      await p.goto("/");
      await p.getByText("Ask Genie").click();
      await p.getByText("Continue in demo").click();
      if (large) {
        await p.locator(".avatar").click();
        await p.getByRole("spinbutton").fill("3000");
        await p.getByText("Save changes").click();
      }
      await p.locator(".pick summary").first().click();
      await p.getByText("Add", { exact: true }).first().click();
      if (info.project.name === "mobile")
        await p.getByText(/View cart/).click();
      if (large)
        for (let i = 1; i < 8; i++)
          await p.getByLabel("Increase quantity").click();
      await p.getByText("Review order", { exact: true }).click();
      if (!large) {
        await p.getByText("Edit cart").click();
        await p.getByText("Review order", { exact: true }).click();
        await expect(p.getByText("Review your order")).toBeVisible();
        await p.screenshot({ path: info.outputPath("review.png") });
      }
      await p.getByText("Confirm order", { exact: true }).click();
      if (large) {
        await expect(p.getByRole("dialog")).toBeVisible();
        await p.getByText(/Place order · ₹2288/).click();
        await expect(p.getByText("Order TG-2041")).toBeVisible();
        await p.clock.fastForward(46000);
        await expect(
          p.getByText("Preparing", { exact: true }).first(),
        ).toBeVisible();
        await expect(p.getByText("Cancel order")).toHaveCount(0);
        await p.clock.fastForward(80000);
        await p.getByText("← Your orders").click();
        await p.getByText("View receipt").click();
        await expect(p.locator("b[aria-live]")).toHaveText("Delivered");
        await p.screenshot({
          path: info.outputPath("receipt.png"),
          fullPage: true,
        });
      } else {
        await p.getByText("Cancel order", { exact: true }).click();
        await p.getByText("Keep order").click();
        await p.getByText("Cancel order", { exact: true }).click();
        await p.getByText("Confirm cancellation").click();
        await expect(p.locator("b[aria-live]")).toHaveText("Cancelled");
      }
    },
  );
test("expired review and signed-out history", async ({ page: p }, info) => {
  await p.clock.install();
  await p.goto("/");
  await p.getByText("Sign in", { exact: true }).click();
  await p.getByText("Continue in demo").click();
  await p.getByText("Nearby restaurants", { exact: true }).click();
  await p.getByText("Under ₹300", { exact: true }).click();
  await p.getByText("View menu").first().click();
  await p.getByText("Add", { exact: true }).first().click();
  if (info.project.name === "mobile") await p.getByText(/View cart/).click();
  await p.getByText("Review order", { exact: true }).click();
  await expect(p.getByText("Review your order")).toBeVisible();
  await p.clock.fastForward(301000);
  await expect(p.getByText("Review expired")).toBeVisible();
  await expect(p.getByText("Confirm order")).toHaveCount(0);
  await p.locator(".avatar").click();
  await p.getByText("Sign out").click();
  await expect(p.getByText("Sign in", { exact: true })).toBeVisible();
  await p.goBack();
  await expect(p.getByText("Welcome back")).toBeVisible();
  await p.getByText("Continue in demo").click();
  await expect(p.getByText("What sounds good?")).toBeVisible();
});
