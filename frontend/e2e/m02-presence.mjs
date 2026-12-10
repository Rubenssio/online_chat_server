// M02 end-to-end check against the running stack: presence across tabs and users, through nginx.
// Run inside the Playwright image on the compose network; see "Commands" in the root CLAUDE.md
// (replace m01-accounts.mjs with this file). Takes about 80 seconds: it waits for the real 60 s AFK limit.
import { chromium } from "playwright";

const WEB = process.env.WEB_URL ?? "http://web";
const OUT = process.env.OUT_DIR ?? "/out";
const stamp = Date.now();

function check(condition, message) {
  if (!condition) throw new Error(`FAILED: ${message}`);
  console.log(`ok - ${message}`);
}

async function shot(page, name) {
  await page.screenshot({ path: `${OUT}/m02-${name}.png`, fullPage: true });
}

async function registerIn(page, name) {
  await page.goto(`${WEB}/register`);
  await page.getByLabel("Email").fill(`${name}@example.com`);
  await page.getByLabel("Username").fill(name);
  await page.getByLabel(/^Password/).fill("presence-pass-1");
  await page.getByLabel("Confirm password").fill("presence-pass-1");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByRole("heading", { name: `Welcome, ${name}` }).waitFor();
  return page.evaluate(async () => (await (await fetch("/api/auth/me")).json()).id);
}

const ownStatus = (page) => page.getByRole("status", { name: "Your status" });

async function expectOwnStatus(page, label, timeout = 5000) {
  await ownStatus(page).getByText(label, { exact: true }).waitFor({ timeout });
}

/** Opens a raw observer socket in `page` that records presence frames with arrival times. */
async function startObserver(page) {
  await page.evaluate(
    () =>
      new Promise((resolve, reject) => {
        window.__frames = [];
        const ws = new WebSocket(`ws://${location.host}/ws`);
        ws.onmessage = (event) => {
          const frame = JSON.parse(event.data);
          window.__frames.push({ ...frame, at: Date.now() });
          if (frame.type === "ready") resolve();
        };
        ws.onclose = (event) => reject(new Error(`observer closed ${event.code}`));
      }),
  );
}

/** Waits for a presence frame about `userId` with `status`; returns how long after `since` it arrived. */
// Polls from Node: `waitForFunction` would need 'unsafe-eval', which the app's CSP (rightly) forbids.
// Browser and Node share the container's clock, so times compare directly.
async function observed(page, userId, status, since, timeout = 10000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    const at = await page.evaluate(
      ({ userId, status, since }) =>
        window.__frames.find(
          (f) => f.type === "presence" && f.user_id === userId && f.status === status && f.at >= since,
        )?.at ?? null,
      { userId, status, since },
    );
    if (at !== null) return at - since;
    await new Promise((r) => setTimeout(r, 50));
  }
  throw new Error(`no ${status} frame for user ${userId}`);
}

const browser = await chromium.launch();
try {
  // Bob observes; Alice has two tabs in one browser.
  const bobContext = await browser.newContext({ viewport: { width: 1200, height: 800 } });
  const bob = await bobContext.newPage();
  await registerIn(bob, `bob_${stamp}`);
  await startObserver(bob);

  const aliceContext = await browser.newContext({ viewport: { width: 1200, height: 800 } });
  const tab1 = await aliceContext.newPage();
  let since = Date.now();
  const aliceId = await registerIn(tab1, `alice_${stamp}`);
  await expectOwnStatus(tab1, "Online");
  check(true, "2.2.1 header shows own status Online");
  check((await observed(bob, aliceId, "online", since)) < 10000, "2.2.1 another user sees Alice come online");
  await shot(tab1, "01-online");

  const tab2 = await aliceContext.newPage();
  await tab2.goto(`${WEB}/`);
  await expectOwnStatus(tab2, "Online");
  check(true, "2.2.3 second tab of the same user is online too");

  // 2.2.2: nobody touches either tab for more than a minute -> AFK in both tabs and for Bob.
  console.log("waiting for the 60 s AFK limit...");
  since = Date.now();
  await expectOwnStatus(tab1, "AFK", 75000);
  await expectOwnStatus(tab2, "AFK", 5000);
  const afkAfter = await observed(bob, aliceId, "afk", since);
  check(afkAfter >= 55000 && afkAfter < 70000, `2.2.2 AFK after ${Math.round(afkAfter / 1000)} s without activity`);
  await shot(tab1, "02-afk");

  // Activity in one tab is enough to be online again (2.2.3), and Bob sees it quickly (2.7.2, 3.2).
  since = Date.now();
  await tab2.mouse.move(200, 300);
  await tab2.mouse.move(220, 320);
  await expectOwnStatus(tab1, "Online");
  const backOnline = await observed(bob, aliceId, "online", since);
  check(backOnline < 2000, `2.7.2 back online seen by another user in ${backOnline} ms (< 2 s)`);

  // Closing one tab keeps Alice online; closing the last makes her offline at once.
  await tab2.close();
  await new Promise((r) => setTimeout(r, 1000));
  check(
    !(await bob.evaluate((id) => window.__frames.some((f) => f.user_id === id && f.status === "offline"), aliceId)),
    "2.2.3 closing one of two tabs keeps the user online",
  );
  since = Date.now();
  await tab1.close();
  const offlineAfter = await observed(bob, aliceId, "offline", since);
  check(offlineAfter < 2000, `2.2.3 offline ${offlineAfter} ms after the last tab closed (< 2 s)`);

  // Signing out in one tab ends the session; its other tab notices without a reload.
  const tab3 = await aliceContext.newPage();
  await tab3.goto(`${WEB}/`);
  await expectOwnStatus(tab3, "Online");
  const tab4 = await aliceContext.newPage();
  await tab4.goto(`${WEB}/`);
  await expectOwnStatus(tab4, "Online");
  await tab3.getByRole("button", { name: "Sign out" }).click();
  await tab4.getByRole("heading", { name: "Sign in" }).waitFor({ timeout: 5000 });
  check(true, "2.2.4 the other tab of a signed-out session shows the sign-in page without a reload");
  await shot(tab4, "03-signed-out-elsewhere");
  await shot(bob, "04-observer");
} finally {
  await browser.close();
}
