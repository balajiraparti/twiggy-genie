import { expect, test, type Page } from "@playwright/test";

// Koramangala, Bengaluru.
const HERE = { latitude: 12.9352, longitude: 77.6245, accuracy: 20 };

const saved = async (p: Page) => {
  const { token } = await p.evaluate(
    () =>
      JSON.parse(sessionStorage.getItem("twiggy_genie_session_v1")!).session,
  );
  const headers = { Authorization: `Bearer ${token}` };
  return (await (await p.request.get("/api/profile", { headers })).json())
    .profile;
};
const preferences = async (p: Page) => {
  await p.goto("/#profile");
  await expect(p.getByText("Profile and preferences")).toBeVisible();
};
const save = async (p: Page) => {
  await p.getByRole("button", { name: "Save changes" }).click();
  await expect(p.getByLabel("Ask Genie")).toBeVisible();
};
const share = (p: Page) =>
  p.getByRole("button", { name: "Use my current location" }).click();

test.describe("with permission", () => {
  test.use({ geolocation: HERE, permissions: ["geolocation"] });

  test("the shared location is saved, kept and removable", async ({
    page: p,
  }) => {
    await p.goto("/#login");
    await p.getByText("Continue in demo").click();
    await expect(p.getByLabel("Ask Genie")).toBeVisible();
    await preferences(p);
    await share(p);
    await expect(
      p.getByText("Your location: 12.93520, 77.62450"),
    ).toBeVisible();
    await save(p);
    const mine = { location_source: "manual", lat: 12.9352, lng: 77.6245 };
    expect(await saved(p)).toMatchObject(mine);

    // Saving something else must not put the city's demo point back.
    await p.reload();
    await preferences(p);
    await p.getByRole("spinbutton").fill("700");
    await save(p);
    expect(await saved(p)).toMatchObject({ ...mine, budget: 700 });

    await preferences(p);
    await p.getByRole("button", { name: "Use demo location" }).click();
    await save(p);
    const demo = await saved(p);
    expect(demo.location_source).toBe("demo");
    expect(demo.lat).not.toBe(HERE.latitude);
  });

  test("a new profile takes the served city around the shared location", async ({
    page: p,
  }) => {
    await p.goto("/#onboard");
    await p.getByLabel("Delivery city").selectOption("Mumbai");
    await share(p);
    await expect(p.getByLabel("Delivery city")).toHaveValue("Bengaluru");
    await p.getByText("Save and start chatting").click();
    await expect(p.getByText("Genie · Bengaluru")).toBeVisible();
    expect(await saved(p)).toMatchObject({
      location_source: "manual",
      lat: 12.9352,
      lng: 77.6245,
    });
  });
});

test.describe("far from every served city", () => {
  test.use({
    geolocation: { latitude: 51.5, longitude: -0.12 },
    permissions: ["geolocation"],
  });

  test("the distance is explained and the city is left alone", async ({
    page: p,
  }) => {
    await p.goto("/#onboard");
    await share(p);
    await expect(p.getByRole("alert")).toHaveText(
      /km from the restaurants in Bengaluru/,
    );
    await expect(p.getByLabel("Delivery city")).toHaveValue("Bengaluru");
  });
});

test("a blocked permission is explained and the demo location stays", async ({
  page: p,
}) => {
  await p.goto("/#onboard");
  await share(p);
  await expect(p.getByRole("status")).toHaveText(/permission is blocked/);
  await expect(p.getByText("Using a demo point in Bengaluru")).toBeVisible();
  await p.getByText("Save and start chatting").click();
  await expect(p.getByLabel("Ask Genie")).toBeVisible();
  expect((await saved(p)).location_source).toBe("demo");
});
