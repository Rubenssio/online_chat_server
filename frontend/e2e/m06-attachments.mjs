// M06 end-to-end check against the running stack: attachments with two real browsers, through nginx.
// Run inside the Playwright image on the compose network; see "Commands" in the root CLAUDE.md
// (replace m01-accounts.mjs with this file).
import { chromium } from "playwright";

const WEB = process.env.WEB_URL ?? "http://web";
const OUT = process.env.OUT_DIR ?? "/out";
const stamp = Date.now();
const LIVE = { timeout: 3000 }; // 3.2: delivered within 3 seconds, without a reload
// A real 1x1 red PNG, so the browser can decode and draw it.
const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg==",
  "base64",
);

function check(condition, message) {
  if (!condition) throw new Error(`FAILED: ${message}`);
  console.log(`ok - ${message}`);
}

async function shot(page, name) {
  await page.screenshot({ path: `${OUT}/m06-${name}.png`, fullPage: true });
}

async function registerIn(page, name) {
  await page.goto(`${WEB}/register`);
  await page.getByLabel("Email").fill(`${name}@example.com`);
  await page.getByLabel("Username").fill(name);
  await page.getByLabel(/^Password/).fill("attach-pass-1234");
  await page.getByLabel("Confirm password").fill("attach-pass-1234");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByRole("heading", { name: `Welcome, ${name}` }).waitFor();
}

function messageItem(page, text) {
  return page.getByRole("list", { name: "Messages" }).getByRole("listitem").filter({ hasText: text });
}

/** GET an attachment from inside the page (its cookie), returning status, a header and the body size. */
async function fetchFile(page, href) {
  return page.evaluate(async (url) => {
    const r = await fetch(url);
    const body = await r.arrayBuffer();
    return { status: r.status, disposition: r.headers.get("content-disposition"), csp: r.headers.get("content-security-policy"), size: body.byteLength };
  }, href);
}

const browser = await chromium.launch();
try {
  const alice = await (await browser.newContext({ viewport: { width: 1280, height: 800 } })).newPage();
  const bob = await (await browser.newContext({ viewport: { width: 1280, height: 800 } })).newPage();
  const aliceName = `alice_${stamp}`;
  const bobName = `bob_${stamp}`;
  await registerIn(alice, aliceName);
  await registerIn(bob, bobName);

  const roomName = `files-${stamp}`;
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

  // 2.6.1-2.6.3: Alice attaches a file with the Attach button, adds a comment and text.
  const fileName = "spec-v3 (final).pdf";
  await alice.getByLabel("Choose a file to attach").setInputFiles({ name: fileName, mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4 spec") });
  await alice.getByRole("textbox", { name: "Comment on the file (optional)" }).fill("latest requirements");
  await alice.getByRole("textbox", { name: "Message" }).fill("Here's the file");
  const sentAt = Date.now();
  await alice.getByRole("button", { name: "Send" }).click();
  const bobFile = messageItem(bob, "Here's the file");
  await bobFile.waitFor(LIVE);
  check(Date.now() - sentAt < 3000, "file message delivered to the other browser within 3 s");
  const fileLink = bobFile.getByRole("link", { name: new RegExp(fileName.replace(/[()]/g, "\\$&")) });
  check((await fileLink.count()) === 1, "original file name shown as a download link");
  check((await bobFile.innerText()).includes("comment: latest requirements"), "comment shown with the file");
  const fileHref = await fileLink.getAttribute("href");
  const got = await fetchFile(bob, fileHref);
  check(got.status === 200 && got.size === 13, "a member downloads the file through nginx");
  check(got.disposition?.startsWith("attachment;") ?? false, "a non-image is always a download");
  check(got.csp?.includes("sandbox") ?? false, "downloads carry a sandboxing CSP");

  // 2.6.2: Bob pastes an image into the message field.
  await bob.getByRole("textbox", { name: "Message" }).click();
  await bob.evaluate((bytes) => {
    const dt = new DataTransfer();
    dt.items.add(new File([new Uint8Array(bytes)], "image.png", { type: "image/png" }));
    const field = document.activeElement;
    field.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true }));
  }, [...PNG]);
  await bob.getByLabel("Attached file image.png").waitFor();
  await bob.getByRole("textbox", { name: "Message" }).fill("pasted screenshot");
  await bob.getByRole("textbox", { name: "Message" }).press("Enter");
  const aliceImg = messageItem(alice, "pasted screenshot").getByRole("img", { name: "image.png" });
  await aliceImg.waitFor(LIVE);
  const drawn = await aliceImg.evaluate(async (img) => {
    await img.decode().catch(() => undefined);
    return img.naturalWidth;
  });
  check(drawn === 1, "pasted image delivered live and drawn inline in the other browser");
  const imgHref = await messageItem(alice, "pasted screenshot").getByRole("link", { name: /image\.png/ }).first().getAttribute("href");
  await shot(alice, "room-with-files");

  // 3.4: limits are enforced by the server, through nginx (body limit above 20 MB).
  const limits = await alice.evaluate(async (id) => {
    async function send(bytes, name) {
      const form = new FormData();
      form.append("file", new File([bytes], name));
      const r = await fetch(`/api/rooms/${id}/attachments`, { method: "POST", body: form, headers: { "X-CSRF-Protection": "1" } });
      return `${r.status} ${(await r.json()).detail ?? "ok"}`;
    }
    const bigImage = new Uint8Array(3 * 1024 * 1024 + 1);
    bigImage.set([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
    return {
      file: await send(new Uint8Array(20 * 1024 * 1024 + 1), "big.bin"),
      image: await send(bigImage, "big.png"),
      exact: await send(new Uint8Array(20 * 1024 * 1024), "exact.bin"),
    };
  }, roomId);
  check(limits.file === "413 file_too_large", `a file over 20 MB is refused (${limits.file})`);
  check(limits.image === "413 image_too_large", `an image over 3 MB is refused (${limits.image})`);
  check(limits.exact.startsWith("201"), `a file of exactly 20 MB is accepted (${limits.exact})`);

  // 2.4.8, 2.6.4, 2.6.5: Alice bans Bob; Bob loses access to the files, including his own image.
  const banned = await alice.evaluate(async ({ id, name }) => {
    const members = await (await fetch(`/api/rooms/${id}/members`)).json();
    const target = members.find((m) => m.username === name);
    const r = await fetch(`/api/rooms/${id}/bans`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Protection": "1" },
      body: JSON.stringify({ user_id: target.id }),
    });
    return r.status;
  }, { id: roomId, name: bobName });
  check(banned === 204, "Alice bans Bob from the room");
  check((await fetchFile(bob, fileHref)).status === 404, "banned Bob can no longer download the room's file");
  check((await fetchFile(bob, imgHref)).status === 404, "banned Bob can no longer download the image he uploaded");
  check((await fetchFile(alice, imgHref)).status === 200, "the file stays stored for remaining members");

  // 2.4.6: deleting the room deletes its files.
  await alice.evaluate(async (id) => {
    await fetch(`/api/rooms/${id}`, { method: "DELETE", headers: { "X-CSRF-Protection": "1" } });
  }, roomId);
  check((await fetchFile(alice, fileHref)).status === 404, "after room deletion its files are gone");
  console.log("M06 e2e: all checks passed");
} finally {
  await browser.close();
}
