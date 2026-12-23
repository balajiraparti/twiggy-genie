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
