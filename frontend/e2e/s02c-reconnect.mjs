// S02c end-to-end check: a WebSocket reconnect keeps the older history the reader has loaded (4.2).
// Playwright's `routeWebSocket` sits between the page and the server, so the test can drop the socket and keep
// it down while the history changes, then let the app reconnect. Runs only when named:
// `... sh /e2e/run-all.sh s02c-reconnect.mjs` (see "Commands" in the root CLAUDE.md).
import { chromium } from "playwright";

const WEB = process.env.WEB_URL ?? "http://web";
const OUT = process.env.OUT_DIR ?? "/out";
const stamp = Date.now();

function check(condition, message) {
  if (!condition) throw new Error(`FAILED: ${message}`);
  console.log(`ok - ${message}`);
}

const label = (n) => `history ${String(n).padStart(3, "0")}`;

const browser = await chromium.launch();
try {
  const page = await (await browser.newContext({ viewport: { width: 1280, height: 800 } })).newPage();

  // Every socket goes through this route. While `offline`, new connections are refused at once.
  let offline = false;
  let current = null;
  let connections = 0;
  await page.routeWebSocket(/\/ws$/, (ws) => {
    if (offline) {
      ws.close({ code: 4000, reason: "test offline" });
      return;
    }
    connections += 1;
    current = ws;
    ws.connectToServer(); // forwards both ways
  });

  const name = `reader_${stamp}`;
  await page.goto(`${WEB}/register`);
  await page.getByLabel("Email").fill(`${name}@example.com`);
  await page.getByLabel("Username").fill(name);
  await page.getByLabel(/^Password/).fill("reconnect-pass-12");
  await page.getByLabel("Confirm password").fill("reconnect-pass-12");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByRole("heading", { name: `Welcome, ${name}` }).waitFor();

  const roomName = `reconnect-${stamp}`;
  await page.getByRole("button", { name: "Create room" }).click();
  const dialog = page.getByRole("dialog", { name: "Create room" });
  await dialog.getByLabel(/^Room name/).fill(roomName);
  await dialog.getByRole("button", { name: "Create" }).click();
  await page.getByRole("heading", { name: `# ${roomName}` }).waitFor();
  const roomId = Number(page.url().split("/").at(-1));

  // 110 messages through the API (the send limit is 120 a minute; the test sends more later).
  const ids = await page.evaluate(
    async ({ roomId, texts }) => {
      const out = [];
      for (const text of texts) {
        const r = await fetch(`/api/rooms/${roomId}/messages`, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-CSRF-Protection": "1" },
          body: JSON.stringify({ text }),
        });
        out.push((await r.json()).id);
      }
      return out;
    },
    { roomId, texts: Array.from({ length: 110 }, (_, i) => label(i + 1)) },
  );
  check(ids.length === 110, "seeded 110 messages");

  // Fresh view: the newest page (61..110); one older page brings 11..110.
  await page.reload();
  const list = page.getByRole("list", { name: "Messages" });
  await list.getByText(label(110), { exact: true }).waitFor();
  await page.getByRole("button", { name: "Load older messages" }).click();
  await list.getByText(label(11), { exact: true }).waitFor();
  check(true, "an older page is loaded (message 11 shown)");

  // Read message 30: scroll it to the top of the history.
  const region = page.getByRole("region", { name: "Message history" });
  const target = list.locator(`[data-message-id="${ids[29]}"]`); // by id: its text changes below
  await target.evaluate((el) => el.scrollIntoView({ block: "start" }));
  await page.waitForTimeout(300);
  const offsetOf = async () =>
    target.evaluate((el) => el.getBoundingClientRect().top - el.closest("[role=region]").getBoundingClientRect().top);
  const offsetBefore = await offsetOf();
  const scrollBefore = await region.evaluate((el) => el.scrollTop);
  check(scrollBefore > 0, "the reader is scrolled up");

  // The socket drops and stays down while the history changes.
  offline = true;
  const before = connections;
  current.close({ code: 4000, reason: "test drop" });
  const api = (method, path, body) =>
    page.evaluate(
      async ({ method, path, body }) => {
        const r = await fetch(path, {
          method,
          headers: { "Content-Type": "application/json", "X-CSRF-Protection": "1" },
          body: body === undefined ? undefined : JSON.stringify(body),
        });
        return r.status;
      },
      { method, path, body },
    );
  const base = `/api/rooms/${roomId}/messages`;
  check((await api("PATCH", `${base}/${ids[29]}`, { text: "history 030 edited while offline" })) === 200, "edit while offline");
  check((await api("DELETE", `${base}/${ids[44]}`)) === 204, "delete while offline");
  // Several new messages shift the page boundaries, so the reload's last page reaches further back than
  // the reader had loaded; the reader must still not be moved (review of PR #29).
  for (const n of [1, 2, 3, 4]) {
    const status = await api("POST", base, { text: `offline extra ${n}` });
    if (status !== 201) throw new Error(`FAILED: extra send ${n} (${status})`);
  }
  const sent = await api("POST", base, { text: "missed while offline" });
  check(sent === 201, `send while offline (${sent})`);
  await page.waitForTimeout(1000);
  check(
    (await list.getByText("history 030 edited while offline").count()) === 0,
    "the open page did not see the edit while offline",
  );

  // Back online: the app reconnects on its own and reloads.
  offline = false;
  await list.getByText("history 030 edited while offline").waitFor({ timeout: 30000 });
  check(connections > before, "the app reconnected");
  check((await list.getByText(label(45), { exact: true }).count()) === 0, "a message deleted while offline is gone");
  check((await list.getByText(label(11), { exact: true }).count()) === 1, "older loaded history (message 11) is kept");
  check((await list.getByText(label(10), { exact: true }).count()) === 0, "no history older than the reader had loaded");
  await list.getByText("missed while offline").waitFor();
  check(true, "a message sent while offline is shown");
  await page.waitForTimeout(300);
  const offsetAfter = await offsetOf();
  check(Math.abs(offsetAfter - offsetBefore) < 40, `the reader keeps their place (moved ${offsetAfter - offsetBefore}px)`);
  await page.screenshot({ path: `${OUT}/s02c-after-reconnect.png` });
} finally {
  await browser.close();
}
