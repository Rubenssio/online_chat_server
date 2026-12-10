// M08 end-to-end check against the running stack: account deletion (2.1.5) with two real browsers, through
// nginx. Run inside the Playwright image on the compose network; see "Commands" in the root CLAUDE.md
// (replace m01-accounts.mjs with this file).
import { chromium } from "playwright";

const WEB = process.env.WEB_URL ?? "http://web";
const OUT = process.env.OUT_DIR ?? "/out";
const stamp = Date.now();
const PASSWORD = "delete-pass-12";
const LIVE = { timeout: 5000 }; // changes pushed over the WebSocket must show up without a reload

function check(condition, message) {
  if (!condition) throw new Error(`FAILED: ${message}`);
  console.log(`ok - ${message}`);
}

async function shot(page, name) {
  await page.screenshot({ path: `${OUT}/m08-${name}.png`, fullPage: true });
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

async function createRoom(page, name) {
  await page.goto(`${WEB}/`);
  await page.getByRole("button", { name: "Create room" }).click();
  const dialog = page.getByRole("dialog", { name: "Create room" });
  await dialog.getByLabel(/^Room name/).fill(name);
  await dialog.getByLabel("Public").check();
  await dialog.getByRole("button", { name: "Create" }).click();
  await page.getByRole("heading", { name: `# ${name}` }).waitFor();
  return new URL(page.url()).pathname;
}

async function join(page, path) {
  await page.goto(`${WEB}${path}`);
  await page.getByRole("button", { name: "Join room" }).click();
  await page.getByRole("textbox", { name: "Message" }).waitFor();
}

async function say(page, text) {
  await page.getByRole("textbox", { name: "Message" }).fill(text);
  await page.getByRole("textbox", { name: "Message" }).press("Enter");
  await page.getByText(text).waitFor(LIVE);
}

const browser = await chromium.launch();
try {
  const alice = await (await browser.newContext({ viewport: { width: 1280, height: 800 } })).newPage();
  const bob = await (await browser.newContext({ viewport: { width: 1280, height: 800 } })).newPage();
  const aliceName = `alice_${stamp}`;
  const bobName = `bob_${stamp}`;
  await registerIn(alice, aliceName);
  await registerIn(bob, bobName);

  // Alice owns a room that bob is in; bob owns a room that alice is in, where alice writes.
  const aliceRoom = `alices-${stamp}`;
  const bobRoom = `bobs-${stamp}`;
  const alicePath = await createRoom(alice, aliceRoom);
  const bobPath = await createRoom(bob, bobRoom);
  await join(bob, alicePath);
  await join(alice, bobPath);
  const farewell = `Bye from alice ${stamp}`;
  await say(alice, farewell);
  await bob.goto(`${WEB}${alicePath}`);
  await bob.getByRole("textbox", { name: "Message" }).waitFor();

  // 2.1.5: the modal says what goes and asks for the password; a wrong one changes nothing.
  await alice.goto(`${WEB}/profile`);
  await alice.getByRole("button", { name: "Delete account…" }).click();
  const modal = alice.getByRole("dialog", { name: "Delete account" });
  check((await modal.textContent()).includes("deletes the rooms you own"), "modal explains the consequences");
  await modal.getByLabel(/^Password/).fill("not-the-password");
  await modal.getByRole("button", { name: "Delete my account" }).click();
  await modal.getByRole("alert").getByText("The password is wrong.").waitFor();
  check(true, "a wrong password is refused");
  await shot(alice, "delete-modal");

  await modal.getByLabel(/^Password/).fill(PASSWORD);
  await modal.getByRole("button", { name: "Delete my account" }).click();
  await alice.getByRole("heading", { name: "Sign in" }).waitFor();
  await alice.getByText("Your account was deleted.").waitFor();
  check(true, "after deletion the user lands on sign-in with a notice");
  await shot(alice, "signed-out");

  // The owned room is gone for bob, live (room_removed "deleted").
  await bob.getByText("This room was deleted.").waitFor(LIVE);
  check(true, "a member of the deleted owner's room sees it deleted, live");
  await shot(bob, "room-deleted");

  // In bob's room, alice's membership is gone but her message stays, as from a deleted user.
  await bob.goto(`${WEB}${bobPath}`);
  await bob.getByRole("list", { name: "Members (1)" }).waitFor(LIVE);
  check(true, "the deleted user is no longer a member of other rooms");
  const kept = bob.getByRole("listitem").filter({ hasText: farewell });
  await kept.waitFor();
  check((await kept.textContent()).includes("deleted user"), "her message in another room stays, as 'deleted user'");
  await shot(bob, "message-kept");

  // The old credentials no longer work.
  await alice.getByLabel("Email").fill(`${aliceName}@example.com`);
  await alice.getByLabel(/^Password/).fill(PASSWORD);
  await alice.getByRole("button", { name: "Sign in" }).click();
  await alice.getByText("Wrong email or password.").waitFor();
  check(true, "the deleted account cannot sign in");

  // Bob can no longer find the room in the catalog.
  await bob.getByRole("link", { name: "Public Rooms", exact: true }).click();
  await bob.getByLabel("Search rooms").fill(aliceRoom);
  await bob.getByRole("button", { name: "Search" }).click();
  await bob.getByText("0 rooms found").waitFor();
  check(true, "the deleted room is gone from the catalog");
} finally {
  await browser.close();
}
