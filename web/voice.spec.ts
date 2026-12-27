import { test, expect, type Page } from "@playwright/test";

// A stand-in microphone and server, so no sound or speech service is used.
const CID = "11111111-1111-1111-1111-111111111111";
const json = (body: unknown, status = 200) => ({
  status,
  contentType: "application/json",
  body: JSON.stringify(body),
});

type Setup = { heard?: string; status?: number; blocked?: boolean };

async function openChat(p: Page, { heard = "", status = 200, blocked }: Setup) {
  await p.addInitScript((blocked) => {
    const w = window as any;
    w.tracksOpen = 0;
    navigator.mediaDevices.getUserMedia = async () => {
      if (blocked) throw new DOMException("no", "NotAllowedError");
      w.tracksOpen++;
      return { getTracks: () => [{ stop: () => (w.tracksOpen = 0) }] } as any;
    };
    w.MediaRecorder = class {
      static isTypeSupported = (t: string) => t === "audio/webm";
      state = "inactive";
      mimeType = "audio/webm";
      ondataavailable: any;
      onstop: any;
      constructor(public stream: unknown) {}
      start() {
        this.state = "recording";
      }
      stop() {
        this.state = "inactive";
        this.ondataavailable({ data: new Blob(["sound"]) });
        setTimeout(() => this.onstop());
      }
    };
  }, blocked);
  const sent: string[] = [];
  await p.route("**/readyz", (r) => r.fulfill(json({ status: "ok" })));
  await p.route("**/api/**", (r) =>
    r.fulfill(json({ code: "NOT_FOUND" }, 404)),
  );
  await p.route("**/api/auth/session", (r) =>
    r.fulfill(
      json({ authenticated: false, auth0_enabled: false, eval_enabled: true }),
    ),
  );
  await p.route("**/api/eval/token", (r) => r.fulfill(json({ token: "demo" })));
  await p.route("**/api/profile", (r) =>
    r.fulfill(
      json({
        profile: {
          city: "Bengaluru",
          address: "Bengaluru demo address",
          diet: "veg",
          allergens: [],
          budget: 500,
          revision: 1,
        },
      }),
    ),
  );
  await p.route("**/api/conversations", (r) =>
    r.fulfill(json({ conversation_id: CID })),
  );
  await p.route(`**/api/conversations/${CID}`, (r) => r.fulfill(json([])));
  await p.route("**/api/transcribe", (r) => {
    expect(r.request().headers()["content-type"]).toBe("audio/webm");
    return r.fulfill(
      json(
        status === 200
          ? { text: heard }
          : { code: "TRANSCRIPTION_UNAVAILABLE" },
        status,
      ),
    );
  });
  await p.route("**/api/chat", (r) => {
    sent.push(r.request().postDataJSON().message);
    return r.abort();
  });
  await p.goto("/#login");
  await p.getByText("Continue in demo").click();
  return sent;
}

const box = (p: Page) => p.getByLabel("Ask Genie");
const mic = (p: Page) => p.getByRole("button", { name: "Speak your request" });
const stop = (p: Page) => p.getByRole("button", { name: "Stop listening" });
const open = (p: Page) => p.evaluate(() => (window as any).tracksOpen);
const notice = (p: Page, text: string) =>
  expect(p.getByRole("status").filter({ hasText: text })).toBeVisible();

test("spoken words fill the box and are sent only on Send", async ({
  page: p,
}) => {
  const sent = await openChat(p, { heard: "two masala dosas" });
  await box(p).fill("Order");
  await mic(p).click();
  await stop(p).click();
  await expect(box(p)).toHaveValue("Order two masala dosas");
  expect(await open(p)).toBe(0);
  expect(sent).toEqual([]);

  // The microphone sits directly left of Send.
  const a = (await mic(p).boundingBox())!;
  const b = (await p.getByLabel("Send").boundingBox())!;
  expect(b.x - (a.x + a.width)).toBeGreaterThanOrEqual(0);
  expect(b.x - (a.x + a.width)).toBeLessThan(24);

  await p.getByLabel("Send").click();
  await expect.poll(() => sent).toEqual(["Order two masala dosas"]);
});

test("typing while listening releases the microphone", async ({ page: p }) => {
  await openChat(p, { heard: "late words" });
  await mic(p).click();
  await expect(stop(p)).toBeVisible();
  await box(p).fill("something sweet");
  await expect.poll(() => open(p)).toBe(0);
  await expect(mic(p)).toHaveAttribute("aria-pressed", "false");
  await expect(box(p)).toHaveValue("something sweet");
});

test("a blocked microphone is explained", async ({ page: p }) => {
  await openChat(p, { blocked: true });
  await mic(p).click();
  await notice(p, "microphone is blocked");
  await expect(mic(p)).toHaveAttribute("aria-pressed", "false");
});

test("silence is explained", async ({ page: p }) => {
  await openChat(p, {});
  await mic(p).click();
  await stop(p).click();
  await notice(p, "didn't hear anything");
});

test("a failed recording is explained and typing still works", async ({
  page: p,
}) => {
  await openChat(p, { status: 503 });
  await mic(p).click();
  await stop(p).click();
  await notice(p, "turn that into text");
  await box(p).fill("dosa");
  await expect(box(p)).toHaveValue("dosa");
});
