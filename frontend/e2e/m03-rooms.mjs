// M03 end-to-end check against the running stack: rooms with two real browsers, through nginx.
// Run inside the Playwright image on the compose network; see "Commands" in the root CLAUDE.md
// (replace m01-accounts.mjs with this file).
import { chromium } from "playwright";

const WEB = process.env.WEB_URL ?? "http://web";
const OUT = process.env.OUT_DIR ?? "/out";
const stamp = Date.now();
const LIVE = { timeout: 5000 }; // changes pushed over the WebSocket must show up without a reload

function check(condition, message) {
  if (!condition) throw new Error(`FAILED: ${message}`);
  console.log(`ok - ${message}`);
}

async function shot(page, name) {
  await page.screenshot({ path: `${OUT}/m03-${name}.png`, fullPage: true });
}

async function registerIn(page, name) {
  await page.goto(`${WEB}/register`);
  await page.getByLabel("Email").fill(`${name}@example.com`);
  await page.getByLabel("Username").fill(name);
  await page.getByLabel(/^Password/).fill("rooms-pass-12");
  await page.getByLabel("Confirm password").fill("rooms-pass-12");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByRole("heading", { name: `Welcome, ${name}` }).waitFor();
}

async function createRoom(page, name, description, visibility) {
  // From the home page: inside a room the room list (with this button) starts collapsed.
  await page.goto(`${WEB}/`);
  await page.getByRole("button", { name: "Create room" }).click();
  const dialog = page.getByRole("dialog", { name: "Create room" });
  await dialog.getByLabel(/^Room name/).fill(name);
  await dialog.getByLabel("Description").fill(description);
  await dialog.getByLabel(visibility === "private" ? "Private" : "Public").check();
  await dialog.getByRole("button", { name: "Create" }).click();
  await page.getByRole("heading", { name: `# ${name}` }).waitFor();
}

const browser = await chromium.launch();
try {
  const alice = await (await browser.newContext({ viewport: { width: 1280, height: 800 } })).newPage();
  const bob = await (await browser.newContext({ viewport: { width: 1280, height: 800 } })).newPage();
  const aliceName = `alice_${stamp}`;
  const bobName = `bob_${stamp}`;
  await registerIn(alice, aliceName);
  await registerIn(bob, bobName);

  // 2.4.1-2.4.3: alice creates a public room; bob finds it in the catalog by searching and joins.
  const lobby = `lobby-${stamp}`;
  await createRoom(alice, lobby, "Say hi to everyone", "public");
  check(await alice.getByRole("button", { name: "Manage room" }).isVisible(), "owner sees Manage room");
  await bob.getByRole("link", { name: "Public Rooms", exact: true }).click();
  await bob.getByLabel("Search rooms").fill(`LOBBY-${stamp}`);
  await bob.getByRole("button", { name: "Search" }).click();
  const row = bob.getByRole("row", { name: new RegExp(lobby) });
  await row.waitFor();
  check((await row.textContent()).includes("Say hi to everyone"), "catalog shows the description");
  await shot(bob, "catalog");
  await bob.getByRole("button", { name: `Join ${lobby}` }).click();
  await bob.getByRole("heading", { name: `# ${lobby}` }).waitFor();
  check(await bob.getByRole("button", { name: "Leave room" }).isVisible(), "member can leave");

  // Alice's member list updates live (room_changed) and shows bob online.
  const aliceMembers = alice.getByRole("list", { name: "Members (2)" });
  await aliceMembers.waitFor(LIVE);
  await aliceMembers.locator(`[data-member="${bobName}"]`).getByText("Online").waitFor(LIVE);
  check(true, "owner sees the new member live, with presence");
  await shot(alice, "room-owner");

  // 2.4.7/2.4.8 and 4.5: alice bans bob from the Manage Room modal; bob loses the room live.
  await alice.getByRole("button", { name: "Manage room" }).click();
  const manage = alice.getByRole("dialog", { name: /Manage room/ });
  await manage.getByRole("button", { name: `Make admin (${bobName})` }).waitFor();
  await shot(alice, "manage-members");
  await manage.getByRole("button", { name: `Ban ${bobName}` }).click();
  await alice.getByRole("dialog", { name: `Ban ${bobName}?` }).getByRole("button", { name: "Ban" }).click();
  await bob.getByText("You were removed from this room").waitFor(LIVE);
  check(true, "banned member is moved out of the room live");
  await shot(bob, "banned");
  await manage.getByRole("tab", { name: "Banned users" }).click();
  const banRow = manage.getByRole("row", { name: new RegExp(bobName) });
  await banRow.waitFor();
  check((await banRow.textContent()).includes(aliceName), "ban list shows who banned");
  await shot(alice, "manage-bans");

  // A banned user cannot rejoin.
  await bob.goto(`${WEB}/rooms`);
  await bob.getByLabel("Search rooms").fill(lobby);
  await bob.getByRole("button", { name: "Search" }).click();
  await bob.getByRole("button", { name: `Join ${lobby}` }).click();
  await bob.getByRole("alert").getByText("You are banned from this room.").waitFor();
  check(true, "banned user cannot rejoin");

  // Unban: bob can join again.
  await banRow.getByRole("button", { name: `Unban ${bobName}` }).click();
  await manage.getByText("Nobody is banned from this room.").waitFor();
  await alice.keyboard.press("Escape");
  await bob.getByRole("button", { name: `Join ${lobby}` }).click();
  await bob.getByRole("heading", { name: `# ${lobby}` }).waitFor();
  check(true, "unbanned user can join again");

  // 2.4.4/2.4.9: a private room is not in the catalog; bob joins it by invitation.
  const secret = `secret-${stamp}`;
  await createRoom(alice, secret, "Core team only", "private");
  await bob.goto(`${WEB}/rooms`);
  await bob.getByLabel("Search rooms").fill(secret);
  await bob.getByRole("button", { name: "Search" }).click();
  await bob.getByText("0 rooms found").waitFor();
  check(true, "private room is not in the catalog");
  await alice.getByRole("button", { name: "Invite user" }).click();
  await alice.getByLabel("Invite by username").fill(bobName);
  await alice.getByRole("button", { name: "Send invite" }).click();
  await alice.getByText(`Invitation sent to ${bobName}.`).waitFor();
  await bob.getByRole("link", { name: "Invitations: 1 pending" }).waitFor(LIVE);
  check(true, "invitee sees the invitation live");
  await bob.getByRole("link", { name: "Invitations: 1 pending" }).click();
  await shot(bob, "invitations");
  await bob.getByRole("button", { name: `Accept invitation to ${secret}` }).click();
  await bob.getByRole("heading", { name: `# ${secret}` }).waitFor();
  check(await bob.getByRole("button", { name: "Manage room" }).count() === 0, "plain member has no Manage room");
  await shot(bob, "private-room");

  // 2.4.5: the owner cannot leave; the owner deletes the room and the member is told live.
  check(await alice.getByRole("button", { name: "Leave room" }).count() === 0, "owner has no Leave button");
  await alice.getByRole("button", { name: "Manage room" }).click();
  const manage2 = alice.getByRole("dialog", { name: /Manage room/ });
  await manage2.getByRole("tab", { name: "Settings" }).click();
  await shot(alice, "manage-settings");
  await manage2.getByRole("button", { name: "Delete room" }).click();
  await alice.getByRole("dialog", { name: `Delete # ${secret}?` }).getByRole("button", { name: "Delete room" }).click();
  await alice.getByRole("heading", { name: `Welcome, ${aliceName}` }).waitFor();
  await bob.getByText("This room was deleted.").waitFor(LIVE);
  check(true, "member of a deleted room is told live");
  console.log("M03 e2e: all checks passed");
} finally {
  await browser.close();
}
