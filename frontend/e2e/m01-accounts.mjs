// M01 end-to-end check against the running stack (real browser, backend, database and Mailpit).
// Run inside the Playwright image on the compose network; see "Commands" in the root CLAUDE.md.
// Screenshots go to /out. Exits non-zero on the first failed expectation.
import { chromium } from "playwright";

const WEB = process.env.WEB_URL ?? "http://web";
const MAILPIT = process.env.MAILPIT_URL ?? "http://mailpit:8025";
const OUT = process.env.OUT_DIR ?? "/out";
const stamp = Date.now();
const email = `e2e-${stamp}@example.com`;
const username = `e2e_${stamp}`;

function check(condition, message) {
  if (!condition) throw new Error(`FAILED: ${message}`);
  console.log(`ok - ${message}`);
}

async function shot(page, name) {
  await page.screenshot({ path: `${OUT}/m01-${name}.png`, fullPage: true });
}

async function resetLinkFor(address) {
  for (let i = 0; i < 20; i++) {
    const list = await (await fetch(`${MAILPIT}/api/v1/search?query=${encodeURIComponent(`to:${address}`)}`)).json();
    const first = list.messages?.[0];
    if (first) {
      const message = await (await fetch(`${MAILPIT}/api/v1/message/${first.ID}`)).json();
      const match = /https?:\/\/\S+\/reset-password\?token=\S+/.exec(message.Text);
      if (match) return match[0];
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error("reset mail not found in Mailpit");
}

const browser = await chromium.launch();
try {
  const a = await browser.newContext({ viewport: { width: 1200, height: 800 } });
  const pageA = await a.newPage();

  // 2.1.1 register (signs in).
  await pageA.goto(`${WEB}/register`);
  await shot(pageA, "01-register");
  await pageA.getByLabel("Email").fill(email);
  await pageA.getByLabel("Username").fill(username);
  await pageA.getByLabel(/^Password/).fill("first-pass-1");
  await pageA.getByLabel("Confirm password").fill("first-pass-1");
  await pageA.getByRole("button", { name: "Create account" }).click();
  await pageA.getByRole("heading", { name: `Welcome, ${username}` }).waitFor();
  check(true, "register signs in");
  await shot(pageA, "02-home");

  // 2.1.3 persistent login: a reload keeps the user signed in.
  await pageA.reload();
  await pageA.getByRole("heading", { name: `Welcome, ${username}` }).waitFor();
  check(true, "reload keeps the session");

  // 2.1.2 duplicate username from a second browser.
  const b = await browser.newContext({ viewport: { width: 1200, height: 800 } });
  const pageB = await b.newPage();
  await pageB.goto(`${WEB}/register`);
  await pageB.getByLabel("Email").fill(`other-${email}`);
  await pageB.getByLabel("Username").fill(username.toUpperCase());
  await pageB.getByLabel(/^Password/).fill("first-pass-1");
  await pageB.getByLabel("Confirm password").fill("first-pass-1");
  await pageB.getByRole("button", { name: "Create account" }).click();
  await pageB.getByRole("alert").filter({ hasText: "This username is taken." }).waitFor();
  check(true, "username is unique case-insensitively");

  // 2.1.4 forgot + reset through Mailpit, from browser B.
  await pageB.goto(`${WEB}/forgot-password`);
  await pageB.getByLabel("Email").fill(email);
  await pageB.getByRole("button", { name: "Send reset link" }).click();
  await pageB.getByRole("status").filter({ hasText: "If an account exists" }).waitFor();
  check(await pageB.getByRole("link", { name: "http://localhost:8025" }).isVisible(), "dev mailbox hint shown");
  await shot(pageB, "03-forgot-sent");
  const link = (await resetLinkFor(email)).replace(/^https?:\/\/[^/]+/, WEB);
  await pageB.goto(link);
  await pageB.getByLabel(/^New password/).fill("second-pass-2");
  await pageB.getByLabel("Confirm new password").fill("second-pass-2");
  await pageB.getByRole("button", { name: "Set new password" }).click();
  await pageB.getByRole("status").filter({ hasText: "Your password was changed" }).waitFor();
  await shot(pageB, "04-reset-done");
  check(true, "password reset via mailed link");

  // Reset signed out every session, including browser A.
  await pageA.reload();
  await pageA.getByRole("heading", { name: "Sign in" }).waitFor();
  check(true, "reset signed out the other browser");

  // 2.1.3 sign in on both browsers with the new password.
  for (const page of [pageA, pageB]) {
    await page.goto(`${WEB}/signin`);
    await page.getByLabel("Email").fill(email.toUpperCase());
    await page.getByLabel("Password").fill("second-pass-2");
    await page.getByRole("button", { name: "Sign in" }).click();
    await page.getByRole("heading", { name: `Welcome, ${username}` }).waitFor();
  }
  check(true, "sign in with new password in two browsers");

  // 2.2.4 sessions list in A shows both; sign out B from A.
  await pageA.getByRole("link", { name: "Sessions" }).click();
  await pageA.getByRole("table", { name: "Active sessions" }).waitFor();
  const rows = pageA.getByRole("row");
  check((await rows.count()) === 3, "two sessions listed (plus header row)");
  check(await pageA.getByText("This browser").isVisible(), "current session marked");
  await shot(pageA, "05-sessions");
  await pageA.getByRole("button", { name: /^Sign out (?!.*this browser).*, IP/ }).click();
  await pageA.getByText(/^Signed out /).waitFor();
  check((await pageA.getByRole("row").count()) === 2, "one session left after revoke");
  await pageB.reload();
  await pageB.getByRole("heading", { name: "Sign in" }).waitFor();
  check(true, "revoked browser is signed out");
  await pageA.reload();
  await pageA.getByRole("table", { name: "Active sessions" }).waitFor();
  check(true, "revoking another session keeps this one");

  // 2.1.4 password change on the profile page.
  // M09: Profile is a menu in the top bar ("Profile ▾" -> Profile).
  await pageA.getByRole("navigation", { name: "Main" }).getByRole("button", { name: "Profile" }).click();
  await pageA.getByRole("menu", { name: "Profile menu" }).getByRole("menuitem", { name: "Profile" }).click();
  await pageA.getByLabel("Current password").fill("second-pass-2");
  await pageA.getByLabel(/^New password/).fill("third-pass-3");
  await pageA.getByLabel("Confirm new password").fill("third-pass-3");
  await pageA.getByRole("button", { name: "Change password" }).click();
  await pageA.getByText("Password changed.").waitFor();
  await shot(pageA, "06-profile");
  check(true, "password change");

  // 2.1.3 sign out ends only this browser.
  await pageA.getByRole("button", { name: "Sign out", exact: true }).click();
  await pageA.getByRole("heading", { name: "Sign in" }).waitFor();
  await shot(pageA, "07-signin");
  check(true, "sign out");
} finally {
  await browser.close();
}
console.log("M01 e2e: all checks passed");
