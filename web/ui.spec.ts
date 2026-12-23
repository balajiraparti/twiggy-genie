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
