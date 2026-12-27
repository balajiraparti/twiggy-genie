import { test, expect } from "@playwright/test";

test("live workspace F32-F37 streaming chat, cart conflict, unknown receipt recovery, activity & cancel", async ({
  page: p,
}, info) => {
  let cartVersion = 1;
  let cartQty = 0;
  let orderCancelled = false;
  let turnSeq = 0;
  let chatCalls = 0;

  await p.route("**/readyz", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ status: "ok" }) }),
  );
  await p.route("**/api/auth/session", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        authenticated: false,
        auth_mode: "none",
        auth0_enabled: true,
        eval_enabled: true,
        onboarding_complete: false,
        mcp_grant: null,
      }),
    }),
  );
  await p.route("**/api/eval/token", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ token: "tok_" + "a".repeat(39) }),
    }),
  );
  await p.route("**/api/profile", (route) => {
    if (route.request().method() === "PUT") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          profile: {
            city: "Bengaluru",
            address: "Indiranagar",
            diet: "veg",
            allergens: ["peanut"],
            budget: 500,
            location_source: "demo",
            lat: 13.0,
            lng: 77.6,
            allergens_acknowledged: true,
            revision: 2,
          },
          cart_blockers: [],
          review_invalidated: false,
        }),
      });
    }
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        profile: {
          city: "Bengaluru",
          address: "Bengaluru demo address",
          diet: "veg",
          allergens: ["peanut"],
          budget: 500,
          location_source: "demo",
          lat: 13.0,
          lng: 77.6,
          allergens_acknowledged: true,
          revision: 1,
        },
        onboarding_complete: true,
      }),
    });
  });
  await p.route("**/api/conversations", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        conversation_id: "11111111-1111-1111-1111-111111111111",
        created_at: new Date().toISOString(),
      }),
    }),
  );
  await p.route("**/api/conversations/11111111-1111-1111-1111-111111111111", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: "[]" }),
  );
  await p.route("**/api/conversations/11111111-1111-1111-1111-111111111111/activity*", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify([
        { type: "model", provider: "gemini", model: "gemini-3.1-flash-lite", outcome: "ok", duration_ms: 420 },
        { type: "tool_finished", tool: "search_restaurants", outcome: "ok", duration_ms: 35 },
      ]),
    }),
  );
  await p.route("**/api/memory*", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        enabled: true,
        facts: [{ scope: "dinner", attribute: "dish:paneer", value: "paneer", polarity: "like", revision: 1 }],
        episodes: [],
      }),
    }),
  );
  await p.route("**/api/cart", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        cart_id: "22222222-2222-2222-2222-222222222222",
        version: cartVersion,
        restaurant_id: cartQty ? "R019" : null,
        restaurant_name: cartQty ? "Royal Co 19" : null,
        lines: cartQty
          ? [
              {
                dish_id: "D0452",
                name: "Schezwan Fried Rice",
                quantity: cartQty,
                unit_price: 286,
                line_total: 286 * cartQty,
                allergens: ["soy"],
                veg_type: "veg",
                spice_level: 4,
                blockers: [],
              },
            ]
          : [],
        total: 286 * cartQty,
        eta_minutes: cartQty ? 25 : null,
        effective_cap: 500,
        blockers: [],
      }),
    }),
  );
  await p.route("**/api/cart/items", async (route) => {
    const body = route.request().postDataJSON();
    if (body.expected_version !== cartVersion) {
      cartVersion += 1;
      return route.fulfill({
        status: 409,
        contentType: "application/json",
        body: JSON.stringify({ code: "VERSION_CONFLICT", message: "Version conflict" }),
      });
    }
    cartVersion += 1;
    cartQty = body.operation === "clear" ? 0 : (body.quantity ?? 1);
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        cart_id: "22222222-2222-2222-2222-222222222222",
        version: cartVersion,
        restaurant_id: cartQty ? "R019" : null,
        restaurant_name: cartQty ? "Royal Co 19" : null,
        lines: cartQty
          ? [
              {
                dish_id: "D0452",
                name: "Schezwan Fried Rice",
                quantity: cartQty,
                unit_price: 286,
                line_total: 286 * cartQty,
                allergens: ["soy"],
                veg_type: "veg",
                spice_level: 4,
                blockers: [],
              },
            ]
          : [],
        total: 286 * cartQty,
        eta_minutes: cartQty ? 25 : null,
        effective_cap: 500,
        blockers: [],
      }),
    });
  });
  await p.route("**/api/chat", (route) => {
    chatCalls += 1;
    turnSeq += 1;
    const req = route.request().postDataJSON();
    const cid = req.conversation_id;
    const tid = req.turn_id;
    let payload: Record<string, unknown>;
    if (req.message === "find fried rice") {
      payload = {
        kind: "suggestions",
        text: "Here are some options. Which one would you like?",
        turn_id: tid,
        conversation_id: cid,
        status: "DONE",
        suggestions: [{ dish_id: "D0452", name: "Schezwan Fried Rice" }],
      };
    } else if (req.action?.operation === "add") {
      cartQty = 1;
      cartVersion += 1;
      payload = {
        kind: "cart",
        text: "Your cart now totals ₹286.",
        turn_id: tid,
        conversation_id: cid,
        status: "DONE",
        cart: {
          cart_id: "22222222-2222-2222-2222-222222222222",
          version: cartVersion,
          restaurant_id: "R019",
          restaurant_name: "Royal Co 19",
          lines: [
            {
              dish_id: "D0452",
              name: "Schezwan Fried Rice",
              quantity: 1,
              unit_price: 286,
              line_total: 286,
              allergens: ["soy"],
              veg_type: "veg",
              spice_level: 4,
              blockers: [],
            },
          ],
          total: 286,
          eta_minutes: 25,
          effective_cap: 500,
          blockers: [],
        },
      };
    } else if (req.action?.type === "preview") {
      payload = {
        kind: "preview",
        text: "Review these terms. Confirm ₹286?",
        turn_id: tid,
        conversation_id: cid,
        status: "DONE",
        review_ref: "ref_1",
        preview: {
          lines: [
            {
              dish_id: "D0452",
              name: "Schezwan Fried Rice",
              quantity: 1,
              unit_price: 286,
              line_total: 286,
              allergens: ["soy"],
              veg_type: "veg",
              spice_level: 4,
              blockers: [],
            },
          ],
          fees: 0,
          total: 286,
          eta_minutes: 25,
          destination_summary: "Bengaluru demo address",
          restaurant_name: "Royal Co 19",
          stage: "FIRST",
          expires_at: new Date(Date.now() + 300000).toISOString(),
          version: cartVersion,
        },
      };
    } else {
      payload = {
        kind: "error",
        text: "Check your cart and order history before retrying.",
        turn_id: tid,
        conversation_id: cid,
        status: "UNKNOWN",
        operation_ref: "op_uncertain_1",
      };
    }
    const sse =
      `event: greeting\ndata: ${JSON.stringify({ type: "greeting", text: "Happy to help!" })}\n\n` +
      `event: done\ndata: ${JSON.stringify(payload)}\n\n`;
    return route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body: sse,
    });
  });
  await p.route("**/api/operations/op_uncertain_1", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        status: "COMMITTED",
        action: "place",
        order_id: "33333333-3333-3333-3333-333333333333",
      }),
    }),
  );
  await p.route("**/api/orders", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        items: [
          {
            order_id: "33333333-3333-3333-3333-333333333333",
            restaurant_name: "Royal Co 19",
            status: orderCancelled ? "CANCELLED" : "PLACED",
            total: 286,
            fees: 0,
            placed_at: new Date().toISOString(),
            can_cancel: !orderCancelled,
            lines: [{ dish_id: "D0452", name: "Schezwan Fried Rice", quantity: 1, unit_price: 286, line_total: 286, allergens: ["soy"], veg_type: "veg", spice_level: 4, blockers: [] }],
          },
        ],
      }),
    }),
  );
  await p.route("**/api/orders/33333333-3333-3333-3333-333333333333", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        order_id: "33333333-3333-3333-3333-333333333333",
        restaurant_name: "Royal Co 19",
        status: orderCancelled ? "CANCELLED" : "PLACED",
        total: 286,
        fees: 0,
        placed_at: new Date().toISOString(),
        can_cancel: !orderCancelled,
        lines: [{ dish_id: "D0452", name: "Schezwan Fried Rice", quantity: 1, unit_price: 286, line_total: 286, allergens: ["soy"], veg_type: "veg", spice_level: 4, blockers: [] }],
      }),
    }),
  );
  await p.route("**/api/orders/33333333-3333-3333-3333-333333333333/cancel", (route) => {
    orderCancelled = true;
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        order_id: "33333333-3333-3333-3333-333333333333",
        restaurant_name: "Royal Co 19",
        status: "CANCELLED",
        total: 286,
      }),
    });
  });

  await p.goto("/#login");
  await expect(p.getByText("Sign in with Auth0")).toBeVisible();
  await p.getByText("Continue in demo").click();

  await expect(p.getByText("What are you in the mood for?")).toBeVisible();
  await p.getByLabel("Ask Genie").fill("find fried rice");
  await p.getByLabel("Send").click();
  await expect(p.getByText("Schezwan Fried Rice")).toBeVisible();
  await p.getByRole("button", { name: "Add", exact: true }).click();
  await expect(p.getByText("Your cart now totals ₹286.")).toBeVisible();

  // Activity tab inspects traces without rerunning chat turn (F34)
  const callsBeforeAct = chatCalls;
  await p.getByRole("link", { name: /Activity/ }).click();
  await expect(p.getByText(/search_restaurants/).first()).toBeVisible();
  expect(chatCalls).toBe(callsBeforeAct);
  await p.getByRole("link", { name: "Chat", exact: true }).click();

  // Checkout preview & UNKNOWN receipt recovery (F36)
  if (info.project.name === "mobile") await p.getByText(/View cart/).click();
  await p.getByRole("button", { name: "Review order in chat" }).click();
  await expect(p.getByText(/Order Preview/)).toBeVisible();
  await p.getByRole("button", { name: "Confirm order" }).click();
  await expect(p.getByText("Order status uncertain")).toBeVisible();
  await p.getByRole("button", { name: "Check order status" }).click();
  await p.getByRole("link", { name: /View recovered receipt/ }).click();

  // Live Orders UI tracking & modal cancellation (F37)
  await expect(p.locator(".checkout").getByText("Royal Co 19")).toBeVisible();
  await p.getByRole("button", { name: "Cancel order" }).click();
  await p.getByRole("button", { name: "Confirm cancellation" }).click();
  await expect(p.locator("b[aria-live]")).toHaveText("CANCELLED");
});
