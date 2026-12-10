// M05 end-to-end check against the running stack: contacts and personal dialogs with real browsers, through
// nginx. Run inside the Playwright image on the compose network; see "Commands" in the root CLAUDE.md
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
  await page.screenshot({ path: `${OUT}/m05-${name}.png`, fullPage: true });
}

async function registerIn(page, name) {
  await page.goto(`${WEB}/register`);
  await page.getByLabel("Email").fill(`${name}@example.com`);
  await page.getByLabel("Username").fill(name);
  await page.getByLabel(/^Password/).fill("contacts-pass-12");
  await page.getByLabel("Confirm password").fill("contacts-pass-12");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByRole("heading", { name: `Welcome, ${name}` }).waitFor();
}

function messageItem(page, text) {
  return page.getByRole("list", { name: "Messages" }).getByRole("listitem").filter({ hasText: text });
}

const browser = await chromium.launch();
try {
  const newPage = async () => (await browser.newContext({ viewport: { width: 1280, height: 860 } })).newPage();
  const alice = await newPage();
  const bob = await newPage();
  const carol = await newPage();
  const aliceName = `alice_${stamp}`;
  const bobName = `bob_${stamp}`;
  const carolName = `carol_${stamp}`;
  await registerIn(alice, aliceName);
  await registerIn(bob, bobName);
  await registerIn(carol, carolName);

  // 2.3.2: Alice sends Bob a friend request by username, with text.
  await alice.getByRole("link", { name: "Contacts", exact: true }).click();
  await alice.getByRole("textbox", { name: "Username" }).fill(bobName);
  await alice.getByRole("textbox", { name: "Message (optional)" }).fill("Hi Bob, it's Alice from work");
  await alice.getByRole("button", { name: "Send friend request" }).click();
  await alice.getByText(`Friend request sent to ${bobName}.`).waitFor();
  check(true, "friend request sent by username with text");

  // Bob sees it live in his sidebar, with the text on the Contacts page.
  await bob.getByRole("link", { name: "Friend requests: 1 pending" }).waitFor(LIVE);
  check(true, "recipient's sidebar shows the pending request without a reload");
  await bob.getByRole("link", { name: "Friend requests: 1 pending" }).click();
  await bob.getByText("Hi Bob, it's Alice from work").waitFor();
  await shot(bob, "incoming-request");

  // 2.3.3: Bob confirms; both see each other as friends with presence.
  await bob.getByRole("button", { name: `Accept friend request from ${aliceName}` }).click();
  await alice.getByRole("list", { name: "Friends", exact: true }).getByRole("link", { name: new RegExp(bobName) }).waitFor(LIVE);
  const bobStatus = await alice
    .getByRole("list", { name: "Friends", exact: true })
    .getByRole("link", { name: new RegExp(bobName) })
    .locator("[data-presence]")
    .getAttribute("data-presence");
  check(bobStatus === "online", `friend shown in the sidebar with presence (${bobStatus})`);

  // 2.5.1: a personal dialog works like a room chat: send, live delivery, reply, edit.
  await alice.getByRole("list", { name: "Friends", exact: true }).getByRole("link", { name: new RegExp(bobName) }).click();
  await alice.getByRole("heading", { name: bobName, level: 1 }).waitFor();
  const aliceInput = alice.getByRole("textbox", { name: "Message" });
  await aliceInput.fill("Hello Bob 👋");
  const sentAt = Date.now();
  await aliceInput.press("Enter");
  await bob.getByRole("list", { name: "Friends", exact: true }).getByRole("link", { name: new RegExp(aliceName) }).click();
  await messageItem(bob, "Hello Bob 👋").waitFor(LIVE);
  check(Date.now() - sentAt < 3000, `dialog message delivered in ${Date.now() - sentAt} ms (< 3 s, incl. navigation)`);

  const liveAt = Date.now();
  await aliceInput.fill("Are you there?");
  await aliceInput.press("Enter");
  await messageItem(bob, "Are you there?").waitFor(LIVE);
  check(Date.now() - liveAt < 3000, `live dialog message in ${Date.now() - liveAt} ms`);

  await messageItem(bob, "Are you there?").first().getByRole("button", { name: /Actions for message/ }).click();
  await bob.getByRole("menuitem", { name: "Reply" }).click();
  await bob.getByRole("textbox", { name: "Message" }).fill("Yes, here");
  await bob.getByRole("textbox", { name: "Message" }).press("Enter");
  await messageItem(alice, "Yes, here").getByLabel(new RegExp(`Quoted message from ${aliceName}`)).waitFor(LIVE);
  check(true, "reply with quote works in a dialog");

  await messageItem(alice, "Hello Bob 👋").first().getByRole("button", { name: /Actions for message/ }).click();
  await alice.getByRole("menuitem", { name: "Edit" }).click();
  await alice.getByRole("textbox", { name: "Edit message" }).fill("Hello Bob 👋 (fixed)");
  await alice.getByRole("textbox", { name: "Edit message" }).press("Enter");
  await messageItem(bob, "(fixed)").getByText("(edited)").waitFor(LIVE);
  check(true, "edit shows the edited marker on the other side");
  await shot(alice, "dialog");

  // A third user cannot read the dialog of two others (the URL shows her own, empty dialog with Bob).
  const bobId = alice.url().split("/").at(-1);
  await carol.goto(`${WEB}/dialogs/${bobId}`);
  await carol.getByText("No messages yet. Say hello!").waitFor();
  check((await carol.getByText("Hello Bob").count()) === 0, "a third user sees none of the dialog");
  check(
    (await carol.getByText("You are not friends, so you cannot send messages here.").count()) === 1,
    "a non-friend cannot write to a user",
  );

  // 2.3.2 from a room: Carol sends Alice a request from a room's member list.
  const roomName = `contacts-${stamp}`;
  await alice.getByRole("button", { name: "Rooms" }).click();
  await alice.getByRole("button", { name: "Create room" }).click();
  const create = alice.getByRole("dialog", { name: "Create room" });
  await create.getByLabel(/^Room name/).fill(roomName);
  await create.getByRole("button", { name: "Create" }).click();
  await alice.getByRole("heading", { name: `# ${roomName}` }).waitFor();
  await carol.goto(alice.url());
  await carol.getByRole("button", { name: "Join room" }).click();
  await carol.getByRole("button", { name: `Add ${aliceName} as a friend` }).click();
  await carol.getByText(`Friend request sent to ${aliceName}.`).waitFor();
  await alice.getByRole("link", { name: "Friend requests: 1 pending" }).waitFor(LIVE);
  check(true, "friend request from a room's member list reaches the recipient");
  await shot(carol, "room-add-friend");

  // 2.3.5: Bob bans Alice. The friendship ends; the history stays visible but frozen for both.
  await alice.goto(`${WEB}/dialogs/${bobId}`);
  await alice.getByRole("textbox", { name: "Message" }).waitFor();
  await bob.getByRole("button", { name: "Ban", exact: true }).click();
  await bob.getByRole("dialog", { name: `Ban ${aliceName}?` }).getByRole("button", { name: "Ban" }).click();
  await bob.getByText(/This conversation is frozen/).waitFor();
  await alice.getByText(/This conversation is frozen/).waitFor(LIVE);
  check((await alice.getByRole("textbox", { name: "Message" }).count()) === 0, "banned user's composer is gone at once");
  check((await messageItem(alice, "Yes, here").count()) === 1, "frozen history stays visible");
  check(
    (await alice.getByRole("list", { name: "Friends", exact: true }).getByRole("link", { name: new RegExp(bobName) }).count()) === 0,
    "friendship ended by the ban",
  );
  await shot(alice, "frozen-dialog");

  // The banned user cannot contact the banner in any way: a new friend request is refused.
  await alice.getByRole("link", { name: "Contacts", exact: true }).click();
  await alice.getByRole("textbox", { name: "Username" }).fill(bobName);
  await alice.getByRole("button", { name: "Send friend request" }).click();
  await alice.getByText("You cannot contact this user.").waitFor();
  check(true, "banned user cannot send a friend request to the banner");

  // 2.3.4: Alice accepts Carol, then removes her; their dialog becomes read-only.
  await alice.getByRole("button", { name: `Accept friend request from ${carolName}` }).click();
  await alice.getByRole("button", { name: `Remove ${carolName} from friends` }).click();
  await alice.getByRole("dialog", { name: `Remove ${carolName} from friends?` }).getByRole("button", { name: "Remove" }).click();
  await alice.getByText("No friends yet. Send a request above or from a room's member list.").waitFor();
  check(true, "friend removed");
  await shot(alice, "contacts-page");
} finally {
  await browser.close();
}
