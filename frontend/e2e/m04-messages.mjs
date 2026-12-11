// M04 end-to-end check against the running stack: room messaging with two real browsers, through nginx.
// Run inside the Playwright image on the compose network; see "Commands" in the root CLAUDE.md
// (replace m01-accounts.mjs with this file).
import { chromium } from "playwright";

const WEB = process.env.WEB_URL ?? "http://web";
const OUT = process.env.OUT_DIR ?? "/out";
const stamp = Date.now();
const LIVE = { timeout: 3000 }; // 3.2: delivered within 3 seconds, without a reload

function check(condition, message) {
  if (!condition) throw new Error(`FAILED: ${message}`);
  console.log(`ok - ${message}`);
}

async function shot(page, name) {
  await page.screenshot({ path: `${OUT}/m04-${name}.png`, fullPage: true });
}

async function registerIn(page, name) {
  await page.goto(`${WEB}/register`);
  await page.getByLabel("Email").fill(`${name}@example.com`);
  await page.getByLabel("Username").fill(name);
  await page.getByLabel(/^Password/).fill("messages-pass-12");
  await page.getByLabel("Confirm password").fill("messages-pass-12");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByRole("heading", { name: `Welcome, ${name}` }).waitFor();
}

function messageItem(page, text) {
  return page.getByRole("list", { name: "Messages" }).getByRole("listitem").filter({ hasText: text });
}

async function openActions(page, text) {
  // .first(): a reply quoting the message matches the text too, and comes after it.
  await messageItem(page, text).first().getByRole("button", { name: /Actions for message/ }).click();
}

async function scrollTop(page) {
  return page.getByRole("region", { name: "Message history" }).evaluate((el) => el.scrollTop);
}

const browser = await chromium.launch();
try {
  const alice = await (await browser.newContext({ viewport: { width: 1280, height: 800 } })).newPage();
  const bob = await (await browser.newContext({ viewport: { width: 1280, height: 800 } })).newPage();
  const aliceName = `alice_${stamp}`;
  const bobName = `bob_${stamp}`;
  await registerIn(alice, aliceName);
  await registerIn(bob, bobName);

  // Alice creates a public room, Bob joins it.
  const roomName = `chat-${stamp}`;
  await alice.getByRole("button", { name: "Create room" }).click();
  const dialog = alice.getByRole("dialog", { name: "Create room" });
  await dialog.getByLabel(/^Room name/).fill(roomName);
  await dialog.getByRole("button", { name: "Create" }).click();
  await alice.getByRole("heading", { name: `# ${roomName}` }).waitFor();
  const roomUrl = alice.url();
  const roomId = Number(roomUrl.split("/").at(-1));
  await bob.goto(roomUrl);
  await bob.getByRole("button", { name: "Join room" }).click();
  await bob.getByRole("textbox", { name: "Message" }).waitFor();

  // 2.5.2, 3.2: multiline text with emoji arrives at the other browser within 3 s.
  const input = alice.getByRole("textbox", { name: "Message" });
  await input.fill("Hello team");
  await input.press("Shift+Enter");
  await input.pressSequentially("second line ");
  await alice.getByRole("button", { name: "Insert emoji" }).click();
  await alice.getByRole("dialog", { name: "Emoji" }).getByRole("button", { name: "rocket" }).click();
  const sentAt = Date.now();
  await input.press("Enter");
  await messageItem(bob, "Hello team").waitFor(LIVE);
  const delivery = Date.now() - sentAt;
  const text = await messageItem(bob, "Hello team").innerText();
  check(text.includes("second line 🚀"), "multiline message with emoji delivered");
  check(delivery < 3000, `delivered to the other browser in ${delivery} ms (< 3 s)`);

  // 2.5.3: Bob replies; Alice sees the quote.
  await openActions(bob, "Hello team");
  await bob.getByRole("menuitem", { name: "Reply" }).click();
  await bob.getByText(/^Replying to/).waitFor();
  await bob.getByRole("textbox", { name: "Message" }).fill("Welcome!");
  await bob.getByRole("textbox", { name: "Message" }).press("Enter");
  await messageItem(alice, "Welcome!").getByLabel(`Quoted message from ${aliceName}`).waitFor(LIVE);
  check(true, "reply shows the quoted original in the other browser");
  await shot(alice, "reply");

  // 2.5.4: Alice edits her message; Bob sees the new text, gray "edited", and the quote follows.
  await openActions(alice, "Hello team");
  await alice.getByRole("menuitem", { name: "Edit" }).click();
  const edit = alice.getByRole("textbox", { name: "Edit message" });
  await edit.fill("Hello everyone");
  await edit.press("Enter");
  await messageItem(bob, "(edited)").first().waitFor(LIVE);
  check((await messageItem(bob, "Hello everyone").count()) === 2, "edit reaches the other browser and its quote");
  const color = await messageItem(bob, "(edited)").first().getByText("(edited)").evaluate((el) => getComputedStyle(el).color);
  check(/rgba?\(\s*0, 0, 0, 0\.38\)/.test(color) || color.includes("158"), `edited marker is gray (${color})`);

  // 2.5.5, 4.5: Alice (owner) deletes Bob's message through a modal dialog; it disappears for Bob.
  await openActions(alice, "Welcome!");
  await alice.getByRole("menuitem", { name: "Delete" }).click();
  const confirm = alice.getByRole("dialog", { name: "Delete message?" });
  await shot(alice, "delete-dialog");
  await confirm.getByRole("button", { name: "Delete" }).click();
  await messageItem(bob, "Welcome!").waitFor({ state: "detached", ...LIVE });
  check(true, "admin deletion reaches the other browser");
  await openActions(bob, "Hello everyone");
  check((await bob.getByRole("menuitem", { name: "Delete" }).count()) === 0, "a plain member cannot delete others' messages");
  await bob.keyboard.press("Escape");

  // 3 KB limit in the composer (bytes, not characters).
  await bob.getByRole("textbox", { name: "Message" }).fill("€".repeat(1025));
  check(await bob.getByRole("button", { name: "Send" }).isDisabled(), "over 3 KB cannot be sent");
  await bob.getByText("Too long: 3075 of 3072 bytes.").waitFor();
  await bob.getByRole("textbox", { name: "Message" }).fill("");

  // 2.5.6, 4.2: long history; infinite scroll loads older pages; no forced autoscroll when scrolled up.
  // Two senders: sending is limited to 120 messages per minute per user (M10).
  for (let i = 1; i <= 130; i += 1) {
    const sender = i % 2 ? alice : bob;
    const response = await sender.request.post(`${WEB}/api/rooms/${roomId}/messages`, {
      headers: { "X-CSRF-Protection": "1" },
      data: { text: `history ${i}` },
    });
    if (response.status() !== 201) throw new Error(`seed message ${i}: ${response.status()}`);
  }
  await bob.reload();
  await messageItem(bob, "history 130").waitFor();
  check((await messageItem(bob, "history 80").count()) === 0, "only the newest page is loaded at first");
  const atBottomTop = await scrollTop(bob);
  check(atBottomTop > 0, "opens scrolled to the newest message");
  const region = bob.getByRole("region", { name: "Message history" });
  await region.evaluate((el) => {
    el.scrollTop = 0;
  });
  await messageItem(bob, "history 80").waitFor({ timeout: 5000 });
  check(true, "scrolling to the top loads older history");
  const keptTop = await scrollTop(bob);
  check(keptTop > 0, "the view stays on the same messages after older ones load");
  await shot(bob, "history");

  await alice.getByRole("textbox", { name: "Message" }).fill("new while bob reads old ones");
  await alice.getByRole("textbox", { name: "Message" }).press("Enter");
  await messageItem(bob, "new while bob reads old ones").waitFor(LIVE);
  check(Math.abs((await scrollTop(bob)) - keptTop) < 2, "no forced autoscroll while reading older messages");
  await bob.getByRole("button", { name: "Jump to newest" }).click();
  await bob.getByRole("button", { name: "Jump to newest" }).waitFor({ state: "detached" });

  await alice.getByRole("textbox", { name: "Message" }).fill("and one more");
  await alice.getByRole("textbox", { name: "Message" }).press("Enter");
  await messageItem(bob, "and one more").waitFor(LIVE);
  await bob.waitForTimeout(200);
  const follow = await region.evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight);
  check(follow < 48, "at the bottom, new messages scroll into view");
  await shot(bob, "room");
  await shot(alice, "room-owner");
} finally {
  await browser.close();
}
