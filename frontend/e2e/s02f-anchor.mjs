// S02f end-to-end check (4.2): edits and deletions above a scrolled-up reader do not move what they see. Runs only when named: `... sh /e2e/run-all.sh s02f-anchor.mjs`.
// One user writes a room history with some tall multi-line messages, scrolls up to the middle, and then
// changes messages above the visible area through the API. The first visible message must stay where it was
// on screen (within 2 px) after each change, and a new message at the bottom must not pull the view down.
import { chromium } from "playwright";

const WEB = process.env.WEB_URL ?? "http://web";
const OUT = process.env.OUT_DIR ?? "/out";
const stamp = Date.now();
const TOLERANCE = 2;

function check(condition, message) {
  if (!condition) throw new Error(`FAILED: ${message}`);
  console.log(`ok - ${message}`);
}

const label = (n) => `anchor ${String(n).padStart(3, "0")}`;
const tall = (n) => [label(n), ...Array.from({ length: 11 }, (_, i) => `line ${i + 2} of a tall message ${n}`)].join("\n");
const TALL = new Set([15, 18, 21, 24, 27]); // 1-based positions of the tall messages
const TOTAL = 60;

const browser = await chromium.launch();
try {
  const page = await (await browser.newContext({ viewport: { width: 1280, height: 800 } })).newPage();

  // Polls a condition evaluated in Node (page.waitForFunction fails under the app's CSP).
  const waitUntil = async (fn, what, timeout = 10000) => {
    const end = Date.now() + timeout;
    while (Date.now() < end) {
      if (await fn()) return;
      await page.waitForTimeout(100);
    }
    throw new Error(`FAILED: timed out waiting for ${what}`);
  };

  const name = `anchor_${stamp}`;
  await page.goto(`${WEB}/register`);
  await page.getByLabel("Email").fill(`${name}@example.com`);
  await page.getByLabel("Username").fill(name);
  await page.getByLabel(/^Password/).fill("anchor-pass-1234");
  await page.getByLabel("Confirm password").fill("anchor-pass-1234");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByRole("heading", { name: `Welcome, ${name}` }).waitFor();

  const roomName = `anchor-${stamp}`;
  await page.getByRole("button", { name: "Create room" }).click();
  const dialog = page.getByRole("dialog", { name: "Create room" });
  await dialog.getByLabel(/^Room name/).fill(roomName);
  await dialog.getByRole("button", { name: "Create" }).click();
  await page.getByRole("heading", { name: `# ${roomName}` }).waitFor();
  const roomId = Number(page.url().split("/").at(-1));

  const api = (method, path, body) =>
    page.evaluate(
      async ({ method, path, body }) => {
        const r = await fetch(path, {
          method,
          headers: { "Content-Type": "application/json", "X-CSRF-Protection": "1" },
          body: body === undefined ? undefined : JSON.stringify(body),
        });
        const text = await r.text();
        return { status: r.status, json: text ? JSON.parse(text) : null };
      },
      { method, path, body },
    );
  const base = `/api/rooms/${roomId}/messages`;

  // Seed the history through the API (well under the send limit of 120 a minute).
  const ids = [];
  for (let n = 1; n <= TOTAL; n += 1) {
    const r = await api("POST", base, { text: TALL.has(n) ? tall(n) : label(n) });
    if (r.status !== 201) throw new Error(`FAILED: seed message ${n} (${r.status})`);
    ids.push(r.json.id);
  }
  check(ids.length === TOTAL, `seeded ${TOTAL} messages, some of them tall`);
  const idOf = (n) => ids[n - 1];

  await page.reload();
  const region = page.getByRole("region", { name: "Message history" });
  const item = (n) => region.locator(`li[data-message-id="${idOf(n)}"]`);
  await item(TOTAL).waitFor();
  for (const n of [15, 18, 21, 24, 27, 40]) {
    await item(n).waitFor({ state: "attached" });
  }
  check(true, "the tall messages and message 40 are loaded");

  // Scroll so message 40 sits near the top of the history region.
  await region.evaluate((el, id) => {
    const target = el.querySelector(`li[data-message-id="${id}"]`);
    el.scrollTop += target.getBoundingClientRect().top - el.getBoundingClientRect().top - 20;
  }, idOf(40));
  await page.waitForTimeout(800);

  // The first message whose bottom is below the region's top: its id and its top relative to the region.
  const firstVisible = () =>
    region.evaluate((el) => {
      const top = el.getBoundingClientRect().top;
      for (const li of el.querySelectorAll("li[data-message-id]")) {
        const r = li.getBoundingClientRect();
        if (r.bottom > top) return { id: li.getAttribute("data-message-id"), offset: r.top - top };
      }
      return null;
    });
  const anchor = await firstVisible();
  check(anchor !== null, `a first visible message exists (id ${anchor?.id})`);
  const anchorPosition = ids.indexOf(Number(anchor.id)) + 1;
  check(anchorPosition > 30 && anchorPosition < 50, `the reader is in the middle of the history (message ${anchorPosition})`);
  const offsetOfAnchor = () =>
    region.evaluate(
      (el, id) =>
        el.querySelector(`li[data-message-id="${id}"]`).getBoundingClientRect().top - el.getBoundingClientRect().top,
      anchor.id,
    );
  const notAtBottom = () => region.evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight > 100);
  check(await notAtBottom(), "the reader is scrolled up, not at the bottom");

  // The changed message must be above the visible area, or the test proves nothing.
  const isAbove = (n) =>
    region.evaluate(
      (el, id) =>
        el.querySelector(`li[data-message-id="${id}"]`).getBoundingClientRect().bottom <= el.getBoundingClientRect().top,
      idOf(n),
    );
  const textOf = (n) => item(n).evaluate((el) => el.textContent ?? "");
  const expectAnchor = async (what) => {
    await page.waitForTimeout(500); // let any layout or scroll correction settle
    const now = await offsetOfAnchor();
    const moved = now - anchor.offset;
    check(Math.abs(moved) <= TOLERANCE, `${what}: the first visible message stays put (moved ${moved.toFixed(1)}px)`);
  };

  // (a) A tall message far above becomes one short line.
  check(await isAbove(15), "message 15 is above the visible area");
  const heightBefore = await item(15).evaluate((el) => el.getBoundingClientRect().height);
  let r = await api("PATCH", `${base}/${idOf(15)}`, { text: "short now" });
  check(r.status === 200, `edit 15 to one short line (${r.status})`);
  await waitUntil(async () => (await textOf(15)).includes("short now"), "the shortened edit in the DOM");
  const heightAfter = await item(15).evaluate((el) => el.getBoundingClientRect().height);
  check(heightBefore - heightAfter > 100, `the edit shrank message 15 by ${(heightBefore - heightAfter).toFixed(0)}px`);
  await expectAnchor("(a) shrinking edit above");

  // (b) A tall message above is deleted.
  check(await isAbove(21), "message 21 is above the visible area");
  r = await api("DELETE", `${base}/${idOf(21)}`);
  check(r.status === 204, `delete 21 (${r.status})`);
  await waitUntil(async () => (await item(21).count()) === 0, "the deleted message to leave the DOM");
  await expectAnchor("(b) deletion above");

  // (c) A short message above becomes much longer.
  check(await isAbove(30), "message 30 is above the visible area");
  const longer = [label(30), ...Array.from({ length: 14 }, (_, i) => `grown line ${i + 2}`)].join("\n");
  r = await api("PATCH", `${base}/${idOf(30)}`, { text: longer });
  check(r.status === 200, `edit 30 to many lines (${r.status})`);
  await waitUntil(async () => (await textOf(30)).includes("grown line 15"), "the grown edit in the DOM");
  await expectAnchor("(c) growing edit above");

  // (d) A new message while scrolled up does not pull the view to the bottom.
  check(await notAtBottom(), "the reader is still not at the bottom");
  r = await api("POST", base, { text: "fresh while reading" });
  check(r.status === 201, `send a new message (${r.status})`);
  await waitUntil(
    async () => (await region.locator(`li[data-message-id="${r.json.id}"]`).count()) === 1,
    "the new message in the DOM",
  );
  await expectAnchor("(d) new message below");
  check(await notAtBottom(), "no forced autoscroll to the new message");

  await page.screenshot({ path: `${OUT}/s02f-anchor.png` });
} finally {
  await browser.close();
}
