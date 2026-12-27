import { expect, test } from "@playwright/test";

test("a new diner signs up, saves a profile, orders, logs out and logs in again", async ({
  page: p,
}, info) => {
  // Desktop and mobile share one database, so each uses its own diner.
  const mobile = info.project.name === "mobile";
  const email = `${info.project.name}-${Date.now()}@example.com`;
  const password = "local test password";
  const fill = async (secret = password) => {
    await p.getByLabel("Email").fill(email);
    await p.getByLabel("Password").fill(secret);
  };

  await p.goto("/#login");
  await p.getByRole("button", { name: "Create an account" }).click();
  await fill();
  await p.getByRole("button", { name: "Sign up" }).click();
  await expect(p.getByText("How do you like to eat?")).toBeVisible();
  await p.getByLabel("Delivery city").selectOption("Mumbai");
  await p.getByRole("button", { name: "Jain", exact: true }).click();
  await p.getByText("Save and start chatting").click();
  await expect(p.getByText("Genie · Mumbai")).toBeVisible();

  // No separate consent step before the chat can use the account.
  await p.getByLabel("Ask Genie").fill("get me a light jain lunch");
  await p.getByLabel("Send").click();
  await p.getByRole("button", { name: "Add", exact: true }).first().click();
  await expect(p.getByText(/Your cart now totals/)).toBeVisible();
  if (mobile) await p.getByText(/View cart/).click();
  await p.getByRole("button", { name: "Review order in chat" }).click();
  await p.getByRole("button", { name: "Confirm order" }).click();
  await expect(p.getByText(/Order placed for ₹/)).toBeVisible();

  await p.goto("/#logout");
  await p.goto("/#orders");
  await expect(p.getByText("Welcome back")).toBeVisible();
  await fill("the wrong password");
  await p.getByRole("button", { name: "Log in" }).click();
  await expect(p.getByRole("alert")).toHaveText(/do not match/);
  await p.screenshot({ path: info.outputPath("login.png"), fullPage: true });
  await fill();
  await p.getByRole("button", { name: "Log in" }).click();
  // Logging in from a protected page returns to that page.
  await expect(p.getByRole("link", { name: "Track / view" })).toHaveCount(1);
  await p.goto("/#profile");
  await expect(p.getByRole("button", { name: "Jain", exact: true })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
});
