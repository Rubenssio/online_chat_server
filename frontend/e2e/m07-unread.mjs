// M07 end-to-end check against the running stack: unread indicators with real browsers, through nginx.
// Run inside the Playwright image on the compose network; see "Commands" in the root CLAUDE.md
// (replace m01-accounts.mjs with this file).
import { chromium } from "playwright";

const WEB = process.env.WEB_URL ?? "http://web";
const OUT = process.env.OUT_DIR ?? "/out";
const stamp = Date.now();
const LIVE = { timeout: 3000 }; // 3.2: within 3 seconds, without a reload

/** Text shows an unread count ("3 unread", "99+ unread"). */
const BADGE = /\d\+? unread/;

function check(condition, message) {
  if (!condition) throw new Error(`FAILED: ${message}`);
  console.log(`ok - ${message}`);
}

async function shot(page, name) {
  await page.screenshot({ path: `${OUT}/m07-${name}.png`, fullPage: true });
}

async function registerIn(page, name) {
  await page.goto(`${WEB}/register`);
  await page.getByLabel("Email").fill(`${name}@example.com`);
  await page.getByLabel("Username").fill(name);
  await page.getByLabel(/^Password/).fill("unread-pass-123");
  await page.getByLabel("Confirm password").fill("unread-pass-123");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByRole("heading", { name: `Welcome, ${name}` }).waitFor();
}

/** Setup through the API, from the page (same origin, its cookie). */
async function call(page, method, path, body) {
  const result = await page.evaluate(
    async ({ method, path, body }) => {
      const res = await fetch(path, {
        method,
        headers: { "Content-Type": "application/json", "X-CSRF-Protection": "1" },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      return { status: res.status, body: res.status === 204 ? null : await res.json() };
    },
    { method, path, body },
  );
  if (result.status >= 300) throw new Error(`${method} ${path} -> ${result.status} ${JSON.stringify(result.body)}`);
  return result.body;
}

const browser = await chromium.launch();
try {
  const aliceCtx = await browser.newContext({ viewport: { width: 1280, height: 860 } });
  const bobCtx = await browser.newContext({ viewport: { width: 1280, height: 860 } });
  const alice = await aliceCtx.newPage();
  let bob = await bobCtx.newPage();
  const aliceName = `alice_${stamp}`;
  const bobName = `bob_${stamp}`;
  const roomName = `news_${stamp}`;
  await registerIn(alice, aliceName);
  await registerIn(bob, bobName);

  const room = await call(alice, "POST", "/api/rooms", { name: roomName });
  await call(alice, "POST", "/api/rooms/" + room.id + "/messages", { text: "history before Bob joined" });
  await call(bob, "POST", `/api/rooms/${room.id}/join`);
  await call(alice, "POST", "/api/friend-requests", { username: bobName });
  const me = await call(alice, "GET", "/api/auth/me");
  await call(bob, "POST", `/api/friend-requests/${me.id}/accept`);

  const roomLink = (page) => page.getByRole("link", { name: new RegExp(`^# ${roomName}`) });
  const aliceLink = (page) =>
    page.getByRole("list", { name: "Friends", exact: true }).getByRole("link", { name: new RegExp(aliceName) });
  await roomLink(bob).waitFor(LIVE);
  await aliceLink(bob).waitFor(LIVE);
  check((await roomLink(bob).getAttribute("aria-label")) === null, "room link has no aria-label override");
  check(!BADGE.test(await roomLink(bob).innerText()), "history from before joining is not unread");

  // 2.7.1, 4.4: new messages from others show up next to the room and the contact, live.
  const sentAt = Date.now();
  await call(alice, "POST", `/api/rooms/${room.id}/messages`, { text: "room one" });
  await call(alice, "POST", `/api/rooms/${room.id}/messages`, { text: "room two" });
  await call(alice, "POST", `/api/dialogs/${(await call(bob, "GET", "/api/auth/me")).id}/messages`, { text: "psst" });
  await bob.getByRole("link", { name: `# ${roomName} 2 unread` }).waitFor(LIVE);
  await aliceLink(bob).filter({ hasText: "1 unread" }).waitFor(LIVE);
  check(true, `room (2) and contact (1) indicators appear in ${Date.now() - sentAt} ms`);
  await shot(bob, "sidebar-unread");

  // A second tab of Bob's shows the same counts; opening the room in tab 1 clears it in both (2.2.3, 2.7.1).
  const bob2 = await bobCtx.newPage();
  await bob2.goto(`${WEB}/`);
  await bob2.getByRole("link", { name: `# ${roomName} 2 unread` }).waitFor(LIVE);
  check(true, "a second tab loads the counts from the server");
  await roomLink(bob).click();
  await bob.getByRole("list", { name: "Messages" }).getByText("room two").waitFor();
  await bob2.getByRole("link", { name: `# ${roomName}`, exact: true }).waitFor(LIVE);
  check(true, "opening the room clears its indicator in the other tab too");
  const header = await bob.getByRole("button", { name: /^Rooms/ }).innerText();
  check(!BADGE.test(header), "collapsed rooms header shows no unread inside the room just read");

  // While the room is open and visible, new messages there are not counted.
  await call(alice, "POST", `/api/rooms/${room.id}/messages`, { text: "while you look" });
  await bob.getByRole("list", { name: "Messages" }).getByText("while you look").waitFor(LIVE);
  await bob.waitForTimeout(500);
  const header2 = await bob.getByRole("button", { name: /^Rooms/ }).innerText();
  check(!BADGE.test(header2), "a message in the open room is read at once");
  check(
    !BADGE.test(await bob2.getByRole("link", { name: new RegExp(`^# ${roomName}`) }).innerText()),
    "and the other tab stays clear",
  );

  // Opening the dialog clears the contact's indicator.
  await aliceLink(bob2).click();
  await bob2.getByRole("list", { name: "Messages" }).getByText("psst").waitFor();
  await aliceLink(bob).filter({ hasNotText: BADGE }).waitFor(LIVE);
  check(true, "opening the dialog clears the contact indicator in every tab");

  // 2.5.6: messages sent while Bob has no tab open are counted when he comes back.
  await bob.close();
  await bob2.close();
  await call(alice, "POST", `/api/rooms/${room.id}/messages`, { text: "offline 1" });
  await call(alice, "POST", `/api/rooms/${room.id}/messages`, { text: "offline 2" });
  await call(alice, "POST", `/api/rooms/${room.id}/messages`, { text: "offline 3" });
  bob = await bobCtx.newPage();
  await bob.goto(`${WEB}/`);
  await bob.getByRole("link", { name: `# ${roomName} 3 unread` }).waitFor(LIVE);
  check(true, "messages sent while offline are shown as unread on return");
  await shot(bob, "offline-return");
  await roomLink(bob).click();
  await bob.getByRole("list", { name: "Messages" }).getByText("offline 3").waitFor();
  await bob.goto(`${WEB}/`);
  await roomLink(bob).waitFor();
  check(!BADGE.test(await roomLink(bob).innerText()), "read state is stored on the server (survives a reload)");
} finally {
  await browser.close();
}
