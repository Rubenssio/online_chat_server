// M09 end-to-end check against the running stack: UI layout (4.1-4.5), accessibility and the UI contract
// (docs/ui-contract.md), through nginx.
// Run inside the Playwright image on the compose network; see "Commands" in the root CLAUDE.md
// (replace m01-accounts.mjs with this file, and install axe-core next to playwright:
// `npm i --silent --no-audit --no-fund playwright@1.49.0 axe-core`).
import fs from "node:fs";
import { chromium } from "playwright";

const WEB = process.env.WEB_URL ?? "http://web";
const OUT = process.env.OUT_DIR ?? "/out";
const AXE_PATH = process.env.AXE_PATH ?? "/tmp/node_modules/axe-core/axe.min.js";
const AXE = fs.readFileSync(AXE_PATH, "utf8");
const stamp = Date.now();
const LIVE = { timeout: 3000 }; // 3.2: delivered within 3 seconds, without a reload
const WIDE = { width: 1280, height: 800 };
const NARROW = { width: 400, height: 800 };
const PASSWORD = "ui-pass-12345";
const SIDEBAR = "Rooms, contacts and members";
const NAV_LINKS = ["Public Rooms", "Private Rooms", "Contacts", "Sessions"];
const MAIN_MENU = ["Public Rooms", "Private Rooms", "Contacts", "Sessions", "Profile", "Delete account", "Sign out"];

function check(condition, message) {
  if (!condition) throw new Error(`FAILED: ${message}`);
  console.log(`ok - ${message}`);
}

async function shot(page, name) {
  await page.screenshot({ path: `${OUT}/m09-${name}.png`, fullPage: true });
}

/** Poll from Node (the CSP forbids page.waitForFunction). Returns the last value once `ok` holds. */
async function poll(page, read, ok, what, timeout = 5000) {
  const end = Date.now() + timeout;
  let last;
  for (;;) {
    last = await read();
    if (ok(last)) return last;
    if (Date.now() > end) throw new Error(`FAILED: ${what} (last: ${JSON.stringify(last)})`);
    await page.waitForTimeout(100);
  }
}

async function registerIn(page, name) {
  await page.goto(`${WEB}/register`);
  await page.getByLabel("Email").fill(`${name}@example.com`);
  await page.getByLabel("Username").fill(name);
  await page.getByLabel(/^Password/).fill(PASSWORD);
  await page.getByLabel("Confirm password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByRole("heading", { name: `Welcome, ${name}` }).waitFor();
}

async function signInIn(page, name) {
  await page.goto(`${WEB}/signin`);
  await page.getByLabel("Email").fill(`${name}@example.com`);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("heading", { name: `Welcome, ${name}` }).waitFor();
}

/** Setup through the API, from the page (same origin, its cookie, the CSRF header). */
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

function messageItem(page, text) {
  return page.getByRole("list", { name: "Messages" }).getByRole("listitem").filter({ hasText: text });
}

const history = (page) => page.getByRole("region", { name: "Message history" });
const sidebar = (page) => page.getByRole("complementary", { name: SIDEBAR });
const mainNav = (page) => page.getByRole("navigation", { name: "Main", exact: true });

async function distanceFromBottom(page) {
  return history(page).evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight);
}

async function waitTitle(page, title) {
  const expected = `${title} · Online Chat`;
  await poll(page, () => page.title(), (t) => t === expected, `document.title is "${expected}"`);
  check(true, `title "${expected}"`);
}

/** Every page: one h1, landmarks, skip link first in Tab order and moving focus into main. */
async function checkPageStructure(page, label, { signedIn, skipLink = true }) {
  const h1 = await page.evaluate(() => document.querySelectorAll("h1").length);
  check(h1 === 1, `${label}: exactly one h1 (${h1})`);
  check((await page.getByRole("banner").count()) === 1, `${label}: banner landmark`);
  check((await mainNav(page).count()) === 1, `${label}: navigation "Main" landmark`);
  check((await page.getByRole("main").count()) === 1, `${label}: main landmark`);
  if (signedIn) check((await sidebar(page).count()) === 1, `${label}: complementary "${SIDEBAR}" landmark`);
  if (!skipLink) return;

  // Forms autofocus their first field (sign in, register, ...): focus already starts inside main, so the
  // skip link is checked by DOM order and by focusing it directly.
  const autofocused = await page.evaluate(() => !!document.activeElement?.closest("main"));
  if (autofocused) {
    check(true, `${label}: focus starts inside main (autofocus)`);
    const firstTabbable = await page.evaluate(() => {
      const el = document.querySelector('a[href], button:not([disabled]), input:not([disabled]), textarea, select, [tabindex]:not([tabindex="-1"])');
      return el?.textContent?.trim();
    });
    check(firstTabbable === "Skip to main content", `${label}: skip link is the first focusable element`);
    await page.getByRole("link", { name: "Skip to main content" }).focus();
  } else {
    await page.keyboard.press("Tab");
  }
  const first = await page.evaluate(() => {
    const el = document.activeElement;
    const r = el?.getBoundingClientRect();
    return {
      tag: el?.tagName,
      text: el?.textContent?.trim(),
      visible: !!r && r.width > 0 && r.height > 0 && r.bottom > 0 && r.right > 0 && r.top < innerHeight,
    };
  });
  check(first.tag === "A" && first.text === "Skip to main content", `${label}: first Tab stop is the skip link`);
  check(first.visible, `${label}: skip link is visible when focused`);
  await page.keyboard.press("Enter");
  await poll(
    page,
    () => page.evaluate(() => ({ id: document.activeElement?.id, tag: document.activeElement?.tagName })),
    (a) => a.id === "main" && a.tag === "MAIN",
    `${label}: skip link moves focus to <main id="main">`,
  );
  check(true, `${label}: skip link moves focus into main`);
}

/** aria-current="page" on the nav link of the current page only. */
async function checkCurrentLink(page, label, current) {
  for (const name of NAV_LINKS) {
    const value = await mainNav(page).getByRole("link", { name, exact: true }).getAttribute("aria-current");
    if (name === current) check(value === "page", `${label}: "${name}" has aria-current="page"`);
    else check(value !== "page", `${label}: "${name}" is not marked current`);
  }
}

/** Visible focus: the focused element (or its wrapper, up to 2 levels) shows an outline or box-shadow that
 * is not there without focus. Leaves the element focused again afterwards. */
async function checkFocusVisible(page, label) {
  const result = await page.evaluate(async () => {
    const el = document.activeElement;
    if (!el || el === document.body) return { ok: false, reason: "nothing focused" };
    // MUI toggles its focus class in a React render after the event: wait two frames before reading.
    const frames = () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    const read = () => {
      const chain = [];
      let node = el;
      for (let i = 0; node && i < 3; i += 1, node = node.parentElement) {
        const s = getComputedStyle(node);
        chain.push({
          outline: s.outlineStyle !== "none" && parseFloat(s.outlineWidth) > 0 ? `${s.outlineStyle} ${s.outlineWidth} ${s.outlineColor}` : "",
          shadow: s.boxShadow && s.boxShadow !== "none" ? s.boxShadow : "",
        });
      }
      return chain;
    };
    const focused = read();
    const differsFrom = (other) =>
      focused.some((f, i) => (f.outline || f.shadow) && (f.outline !== other[i]?.outline || f.shadow !== other[i]?.shadow));
    el.blur();
    // Poll (up to ~60 frames, about 1 s): under load React may need more than a frame or two.
    let unfocused = read();
    for (let i = 0; i < 60 && !differsFrom(unfocused); i += 1) {
      await frames();
      unfocused = read();
    }
    el.focus();
    await frames();
    const differs = differsFrom(unfocused);
    return { ok: differs, tag: el.tagName, focused, unfocused };
  });
  check(result.ok, `${label}: focus is visible (outline or box-shadow on focus) ${result.ok ? "" : JSON.stringify(result)}`);
}

async function tabUntil(page, predicate, what, { back = false, max = 40, arg = null } = {}) {
  for (let i = 0; i < max; i += 1) {
    await page.keyboard.press(back ? "Shift+Tab" : "Tab");
    // predicate runs in the page and inspects document.activeElement.
    if (await page.evaluate(predicate, arg)) return;
  }
  throw new Error(`FAILED: could not reach ${what} with ${back ? "Shift+Tab" : "Tab"}`);
}

async function noHorizontalOverflow(page, label) {
  const m = await page.evaluate(() => ({ scroll: document.documentElement.scrollWidth, inner: innerWidth }));
  check(m.scroll <= m.inner, `${label}: no horizontal overflow (${m.scroll} <= ${m.inner})`);
}

/** axe-core audit: fail on serious/critical, print moderate as info. Screenshot the screen. */
async function audit(page, name) {
  await page.waitForTimeout(400); // let transitions settle
  if (!(await page.evaluate(() => "axe" in window))) await page.addScriptTag({ content: AXE });
  const violations = await page.evaluate(async () => {
    const result = await window.axe.run(document, { resultTypes: ["violations"] });
    return result.violations.map((v) => ({
      id: v.id,
      impact: v.impact,
      help: v.help,
      targets: v.nodes.slice(0, 5).map((n) => n.target.join(" ")),
    }));
  });
  for (const v of violations.filter((x) => x.impact === "moderate" || x.impact === "minor")) {
    console.log(`info - axe ${name}: ${v.impact} ${v.id} (${v.help}) at ${v.targets.join(", ")}`);
  }
  const blocking = violations.filter((x) => x.impact === "serious" || x.impact === "critical");
  check(blocking.length === 0, `axe ${name}: no serious or critical violations ${blocking.length ? JSON.stringify(blocking, null, 1) : ""}`);
  await shot(page, name);
}

const browser = await chromium.launch();
try {
  // ---------- setup (normal contexts, CSP on) ----------
  const aliceCtx = await browser.newContext({ viewport: WIDE });
  const bobCtx = await browser.newContext({ viewport: WIDE });
  const anonCtx = await browser.newContext({ viewport: WIDE });
  const alice = await aliceCtx.newPage();
  const bob = await bobCtx.newPage();
  const anon = await anonCtx.newPage();
  const aliceName = `alice_${stamp}`;
  const bobName = `bob_${stamp}`;
  const roomName = `ui-${stamp}`;
  await registerIn(alice, aliceName);
  await registerIn(bob, bobName);

  const room = await call(alice, "POST", "/api/rooms", { name: roomName, description: "UI and accessibility pass" });
  await call(alice, "POST", "/api/rooms", { name: `hidden-${stamp}`, description: "Private corner", visibility: "private" });
  await call(bob, "POST", `/api/rooms/${room.id}/join`);
  const roomMsgs = `/api/rooms/${room.id}/messages`;
  const original = await call(alice, "POST", roomMsgs, { text: "Original plan" });
  await call(bob, "POST", roomMsgs, { text: "Sounds good", reply_to_id: original.id });
  await call(alice, "PATCH", `${roomMsgs}/${original.id}`, { text: "Original plan, revised" });
  for (let i = 1; i <= 40; i += 1) await call(alice, "POST", roomMsgs, { text: `history ${i}` });

  await call(alice, "POST", "/api/friend-requests", { username: bobName });
  const aliceMe = await call(alice, "GET", "/api/auth/me");
  const bobMe = await call(bob, "GET", "/api/auth/me");
  await call(bob, "POST", `/api/friend-requests/${aliceMe.id}/accept`);
  const hello = await call(alice, "POST", `/api/dialogs/${bobMe.id}/messages`, { text: "Hi Bob, lunch?" });
  await call(bob, "POST", `/api/dialogs/${aliceMe.id}/messages`, { text: "Yes, at noon", reply_to_id: hello.id });

  // Room URL from the sidebar link (the route shape is not part of the contract).
  await alice.goto(`${WEB}/`);
  const roomLink = alice.getByRole("link", { name: new RegExp(`^# ${roomName}`) });
  await roomLink.waitFor(LIVE);
  const roomUrl = new URL(await roomLink.getAttribute("href"), WEB).href;
  const friendLink = (page, name) =>
    page.getByRole("list", { name: "Friends", exact: true }).getByRole("link", { name: new RegExp(name) });

  // ---------- contract: signed-out pages ----------
  for (const [path, title] of [
    ["/signin", "Sign in"],
    ["/register", "Register"],
    ["/forgot-password", "Forgot password"],
  ]) {
    await anon.goto(`${WEB}${path}`);
    await waitTitle(anon, title);
    await checkPageStructure(anon, title, { signedIn: false });
  }

  // ---------- contract: signed-in pages, nav aria-current ----------
  for (const [path, title, current] of [
    ["/", "Home", null],
    ["/rooms", "Public rooms", "Public Rooms"],
    ["/rooms/private", "Private rooms", "Private Rooms"],
    ["/contacts", "Contacts", "Contacts"],
    ["/sessions", "Sessions", "Sessions"],
    ["/profile", "Profile", null],
  ]) {
    await alice.goto(`${WEB}${path}`);
    await waitTitle(alice, title);
    await checkPageStructure(alice, title, { signedIn: true });
    await checkCurrentLink(alice, title, current);
  }
  check((await alice.getByRole("status", { name: "Your status" }).count()) === 1, 'own presence is a status "Your status"');

  // Visible focus on a nav link, reached with Tab.
  await alice.goto(`${WEB}/`);
  await waitTitle(alice, "Home");
  await tabUntil(alice, () => document.activeElement?.textContent?.trim() === "Public Rooms", 'the "Public Rooms" link');
  await checkFocusVisible(alice, "nav link");

  // Profile menu (wide).
  const profileButton = alice.getByRole("banner").getByRole("button", { name: "Profile", exact: true });
  check((await profileButton.getAttribute("aria-haspopup")) === "menu", 'Profile button has aria-haspopup="menu"');
  await profileButton.click();
  const profileMenu = alice.getByRole("menu", { name: "Profile menu" });
  await profileMenu.waitFor();
  check(await profileMenu.getByRole("menuitem", { name: "Profile", exact: true }).isVisible(), 'Profile menu has "Profile"');
  check(await profileMenu.getByRole("menuitem", { name: "Delete account" }).isVisible(), 'Profile menu has "Delete account"');
  await profileMenu.getByRole("menuitem", { name: "Profile", exact: true }).click();
  await waitTitle(alice, "Profile");
  await profileButton.click();
  await alice.getByRole("menu", { name: "Profile menu" }).getByRole("menuitem", { name: "Delete account" }).click();
  const deleteDialog = alice.getByRole("dialog", { name: "Delete account" });
  await deleteDialog.waitFor();
  check(true, '"Delete account" opens the dialog "Delete account"');
  await alice.keyboard.press("Escape");
  await deleteDialog.waitFor({ state: "detached", timeout: 3000 });
  check(true, "Escape closes the Delete account dialog");
  check(
    (await alice.getByRole("banner").getByRole("button", { name: "Sign out", exact: true }).count()) === 1,
    'wide top menu has "Sign out"',
  );

  // Hide / Show sidebar with aria-expanded, kept across reloads.
  await alice.goto(`${WEB}/`);
  await waitTitle(alice, "Home");
  const hide = alice.getByRole("button", { name: "Hide sidebar" });
  check((await hide.getAttribute("aria-expanded")) === "true", 'Hide sidebar has aria-expanded="true"');
  const controls = await hide.getAttribute("aria-controls");
  check(!!controls && (await alice.locator(`[id="${controls}"]`).count()) === 1, "Hide sidebar has aria-controls pointing at the sidebar");
  await hide.click();
  const show = alice.getByRole("button", { name: "Show sidebar" });
  await show.waitFor();
  check((await show.getAttribute("aria-expanded")) === "false", 'Show sidebar has aria-expanded="false"');
  const collapsedBox = await alice.locator(`[id="${controls}"]`).boundingBox();
  check(collapsedBox === null || collapsedBox.width < 80, "the sidebar is collapsed");
  await alice.reload();
  await alice.getByRole("button", { name: "Show sidebar" }).waitFor();
  check(true, "collapsed sidebar is kept across a reload");
  await alice.getByRole("button", { name: "Show sidebar" }).click();
  await alice.getByRole("button", { name: "Hide sidebar" }).waitFor();
  await alice.reload();
  await alice.getByRole("button", { name: "Hide sidebar" }).waitFor();
  check(true, "shown sidebar is kept across a reload");

  // ---------- 4.1 / 4.1.1 layout in a room ----------
  await bob.goto(`${WEB}/`); // Bob online for presence
  await alice.goto(roomUrl);
  await waitTitle(alice, `# ${roomName}`);
  await messageItem(alice, "history 40").waitFor();
  await checkPageStructure(alice, "room", { signedIn: true });
  const banner = await alice.getByRole("banner").boundingBox();
  const hist = await history(alice).boundingBox();
  const side = await sidebar(alice).boundingBox();
  const composer = await alice.getByRole("textbox", { name: "Message" }).boundingBox();
  check(banner.y + banner.height <= hist.y + 1, "4.1: top menu is above the message area");
  check(hist.x + hist.width <= side.x + 1, "4.1.1: message area is left of the rooms/contacts sidebar");
  check(composer.y >= hist.y + hist.height - 1, "4.1: message input is below the message history");
  check(await alice.getByRole("button", { name: "Send" }).isVisible(), "4.3: Send button");
  check(await alice.getByRole("button", { name: "Attach" }).isVisible(), "4.3: Attach button");
  check(await alice.getByRole("button", { name: "Insert emoji" }).isVisible(), "4.3: Insert emoji button");

  // 2.5.3 / 2.5.4 indicators.
  await messageItem(alice, "Sounds good").getByLabel(`Quoted message from ${aliceName}`).waitFor();
  check(true, "2.5.3: the reply shows the quoted message");
  check(await messageItem(alice, "Original plan, revised").first().getByText("(edited)").isVisible(), '2.5.4: "edited" indicator');

  // Rooms accordion collapsed inside a room; keyboard toggles it.
  const roomsHeader = sidebar(alice).getByRole("button", { name: /^Rooms/ });
  check((await roomsHeader.getAttribute("aria-expanded")) === "false", "4.1.1: rooms accordion is collapsed in a room");
  await roomsHeader.focus();
  await alice.keyboard.press("Enter");
  await poll(alice, () => roomsHeader.getAttribute("aria-expanded"), (v) => v === "true", "Enter expands the Rooms accordion");
  await sidebar(alice).getByRole("link", { name: new RegExp(`^# ${roomName}`) }).waitFor();
  check(true, "Enter expands the Rooms accordion and shows the room links");
  await alice.keyboard.press("Space");
  await poll(alice, () => roomsHeader.getAttribute("aria-expanded"), (v) => v === "false", "Space collapses the Rooms accordion");
  check(true, "Space collapses the Rooms accordion");

  // Members with presence on the right.
  const members = sidebar(alice).getByRole("list", { name: /^Members \(\d+\)/ });
  await members.getByRole("listitem").filter({ hasText: bobName }).getByText("Online").waitFor(LIVE);
  check(true, "4.1.1: room members with their presence are shown in the sidebar");
  await shot(alice, "room-layout");

  // ---------- 4.2 autoscroll and 6. aria-live announcement ----------
  await bob.goto(roomUrl);
  await messageItem(bob, "history 40").waitFor();
  await bob.waitForTimeout(500);
  check((await distanceFromBottom(bob)) < 48, "4.2: room opens at the newest message");
  await call(alice, "POST", roomMsgs, { text: `live at bottom ${stamp}` });
  await messageItem(bob, `live at bottom ${stamp}`).waitFor(LIVE);
  await bob.waitForTimeout(300);
  check((await distanceFromBottom(bob)) < 48, "4.2: at the bottom, a new message from the other user scrolls into view");

  const announced = await poll(
    bob,
    () =>
      bob.evaluate((text) => {
        const scope = document.querySelector("main") ?? document.body;
        const regions = scope.querySelectorAll('[role="status"], [role="log"], [aria-live="polite"], [aria-live="assertive"]');
        return [...regions].some((r) => (r.textContent ?? "").includes(text));
      }, `live at bottom ${stamp}`),
    (v) => v === true,
    "incoming message text appears in a status/aria-live region in main",
    LIVE.timeout,
  );
  check(announced, "aria-live: the other user's incoming message is announced");

  await history(bob).evaluate((el) => {
    el.scrollTop = Math.floor((el.scrollHeight - el.clientHeight) / 2);
  });
  await bob.waitForTimeout(500);
  const readingTop = await history(bob).evaluate((el) => el.scrollTop);
  check((await distanceFromBottom(bob)) > 48, "Bob scrolled up to read older messages");
  await call(alice, "POST", roomMsgs, { text: `while bob reads ${stamp}` });
  await messageItem(bob, `while bob reads ${stamp}`).waitFor(LIVE);
  await bob.waitForTimeout(300);
  const afterTop = await history(bob).evaluate((el) => el.scrollTop);
  check(Math.abs(afterTop - readingTop) < 2, "4.2: no forced autoscroll while scrolled up");
  await history(bob).evaluate((el) => {
    el.scrollTop = el.scrollHeight;
  });

  // ---------- 5. keyboard-only flow (2.5.3, 4.3) ----------
  const box = alice.getByRole("textbox", { name: "Message" });
  await box.focus();
  await checkFocusVisible(alice, "message box");
  await alice.keyboard.type(`kb line one ${stamp}`);
  await alice.keyboard.press("Shift+Enter");
  await alice.keyboard.type("kb line two");
  await alice.keyboard.press("Enter");
  await messageItem(alice, `kb line one ${stamp}`).waitFor(LIVE);
  const kbText = await messageItem(alice, `kb line one ${stamp}`).first().innerText();
  check(kbText.includes(`kb line one ${stamp}\nkb line two`), "Enter sends, Shift+Enter adds a newline");
  check((await box.inputValue()) === "", "the message box is empty after sending");

  const marker = `kb line one ${stamp}`;
  await tabUntil(
    alice,
    (text) => {
      const el = document.activeElement;
      const name = el?.getAttribute("aria-label") ?? el?.textContent ?? "";
      return !!el && /^Actions for message/.test(name) && !!el.closest("li")?.textContent?.includes(text);
    },
    "the actions button of the sent message",
    { back: true, arg: marker },
  );
  check(true, "Shift+Tab from the message box reaches the message's actions button");
  await checkFocusVisible(alice, "message actions button");
  await alice.keyboard.press("Enter");
  await alice.getByRole("menu").waitFor();
  for (let i = 0; i < 5; i += 1) {
    const current = await alice.evaluate(() => document.activeElement?.textContent?.trim());
    if (current === "Reply") break;
    await alice.keyboard.press("ArrowDown");
  }
  check(
    (await alice.evaluate(() => document.activeElement?.getAttribute("role") === "menuitem" && document.activeElement?.textContent?.trim())) === "Reply",
    "arrow keys reach the Reply menu item",
  );
  await alice.keyboard.press("Enter");
  await alice.getByText(/^Replying to/).waitFor();
  check(true, 'Enter on "Reply" starts a reply');
  const inBox = () =>
    alice.evaluate(() => document.activeElement?.tagName === "TEXTAREA" || document.activeElement?.tagName === "INPUT");
  if (!(await inBox())) {
    await tabUntil(
      alice,
      () => {
        const el = document.activeElement;
        return !!el && (el.tagName === "TEXTAREA" || el.tagName === "INPUT") && (el.getAttribute("aria-label") === "Message" || el.labels?.[0]?.textContent?.trim() === "Message");
      },
      "the message box",
    );
  }
  await alice.keyboard.type(`kb reply ${stamp}`);
  await alice.keyboard.press("Enter");
  await messageItem(alice, `kb reply ${stamp}`).getByLabel(`Quoted message from ${aliceName}`).waitFor(LIVE);
  check(true, "2.5.3: the keyboard reply is sent and shows the quoted message");
  await messageItem(bob, `kb reply ${stamp}`).getByLabel(`Quoted message from ${aliceName}`).waitFor(LIVE);
  check(true, "2.5.3: the other user sees the quote too");

  // ---------- personal dialog page ----------
  await alice.goto(`${WEB}/`);
  await friendLink(alice, bobName).click();
  await alice.getByRole("heading", { name: bobName, level: 1 }).waitFor();
  await waitTitle(alice, bobName);
  await messageItem(alice, "Yes, at noon").getByLabel(`Quoted message from ${aliceName}`).waitFor();
  check(true, "2.5.1: the dialog shows the reply quote like a room");

  // ---------- narrow viewport (400x800) ----------
  await alice.setViewportSize(NARROW);
  await alice.goto(`${WEB}/`);
  await waitTitle(alice, "Home");
  const openMenu = alice.getByRole("button", { name: "Open menu" });
  await openMenu.waitFor();
  check((await openMenu.getAttribute("aria-haspopup")) === "menu", 'narrow: "Open menu" has aria-haspopup="menu"');
  check((await alice.getByRole("link", { name: "Public Rooms", exact: true }).count()) === 0, "narrow: wide nav links are replaced");
  check((await alice.getByRole("button", { name: "Sign out", exact: true }).count()) === 0, "narrow: Sign out button is in the menu instead");
  await openMenu.click();
  const mainMenu = alice.getByRole("menu", { name: "Main menu" });
  await mainMenu.waitFor();
  for (const item of MAIN_MENU) {
    check(await mainMenu.getByRole("menuitem", { name: item, exact: true }).isVisible(), `narrow: "Main menu" has "${item}"`);
  }
  await alice.keyboard.press("Escape");
  await mainMenu.waitFor({ state: "detached", timeout: 3000 });
  await noHorizontalOverflow(alice, "narrow home");
  await shot(alice, "narrow-home");

  await openMenu.click();
  await alice.getByRole("menu", { name: "Main menu" }).getByRole("menuitem", { name: "Public Rooms", exact: true }).click();
  await waitTitle(alice, "Public rooms");
  check(true, 'narrow: "Main menu" item navigates');
  await noHorizontalOverflow(alice, "narrow catalog");
  await shot(alice, "narrow-catalog");

  await alice.goto(roomUrl);
  await waitTitle(alice, `# ${roomName}`);
  await messageItem(alice, `kb reply ${stamp}`).waitFor();
  await noHorizontalOverflow(alice, "narrow room");
  await shot(alice, "narrow-room");
  await alice.setViewportSize(WIDE);

  // ---------- 1. axe audits (bypassCSP context, only for injecting axe) ----------
  const auditCtx = await browser.newContext({ viewport: WIDE, bypassCSP: true });
  const a = await auditCtx.newPage();
  await a.goto(`${WEB}/signin`);
  await waitTitle(a, "Sign in");
  await audit(a, "signin");
  await a.goto(`${WEB}/register`);
  await waitTitle(a, "Register");
  await audit(a, "register");
  await a.goto(`${WEB}/forgot-password`);
  await waitTitle(a, "Forgot password");
  await audit(a, "forgot-password");

  await signInIn(a, aliceName);
  for (const [path, title, name] of [
    ["/", "Home", "home"],
    ["/rooms", "Public rooms", "catalog"],
    ["/rooms/private", "Private rooms", "private-rooms"],
    ["/contacts", "Contacts", "contacts"],
    ["/sessions", "Sessions", "sessions"],
    ["/profile", "Profile", "profile"],
  ]) {
    await a.goto(`${WEB}${path}`);
    await waitTitle(a, title);
    await audit(a, name);
  }

  await a.goto(roomUrl);
  await waitTitle(a, `# ${roomName}`);
  await messageItem(a, `kb reply ${stamp}`).waitFor();
  await messageItem(a, "Original plan, revised").first().getByText("(edited)").waitFor();
  await audit(a, "room");

  await a.getByRole("button", { name: "Manage room" }).click();
  const manage = a.getByRole("dialog", { name: `Manage room: # ${roomName}` });
  await manage.waitFor();
  for (const tab of ["Members", "Admins", "Banned users", "Invitations", "Settings"]) {
    await manage.getByRole("tab", { name: tab }).click();
    await poll(a, () => manage.getByRole("tab", { name: tab }).getAttribute("aria-selected"), (v) => v === "true", `tab ${tab} selected`);
    await audit(a, `manage-${tab.toLowerCase().replace(/\s+/g, "-")}`);
  }
  await a.keyboard.press("Escape");
  await manage.waitFor({ state: "detached", timeout: 3000 });

  await a.goto(`${WEB}/`);
  await friendLink(a, bobName).click();
  await a.getByRole("heading", { name: bobName, level: 1 }).waitFor();
  await messageItem(a, "Yes, at noon").waitFor();
  await audit(a, "dialog");
} finally {
  await browser.close();
}
