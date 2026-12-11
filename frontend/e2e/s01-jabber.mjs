// S01 end-to-end check against the running stack (requirement 6, Jabber screens), through nginx. Run inside
// the Playwright image on the compose network like the other scenarios, by name:
//   ... sh /e2e/run-all.sh s01-jabber.mjs
// It signs in as the site admin `admin` (the dev default of SITE_ADMINS): registers it with the password
// below on a fresh database, or signs in when it exists. For live rows in the dashboard, keep Jabber clients
// connected meanwhile: `python -m loadtest.xmpp_check --clients 5 --hold 60` (see docs/xmpp.md).
import { readFileSync } from "node:fs";
import { chromium } from "playwright";

const WEB = process.env.WEB_URL ?? "http://web";
const OUT = process.env.OUT_DIR ?? "/out";
const AXE_PATH = process.env.AXE_PATH ?? "/tmp/node_modules/axe-core/axe.min.js";
const AXE = readFileSync(AXE_PATH, "utf8");
const ADMIN_PASSWORD = process.env.ADMIN_PASSWORD ?? "jabber-admin-pass-1";
const stamp = Date.now();
const WIDE = { width: 1280, height: 800 };

function check(condition, message) {
  if (!condition) throw new Error(`FAILED: ${message}`);
  console.log(`ok - ${message}`);
}

async function shot(page, name) {
  await page.screenshot({ path: `${OUT}/s01-${name}.png`, fullPage: true });
}

async function audit(page, name) {
  await page.waitForTimeout(400);
  if (!(await page.evaluate(() => "axe" in window))) await page.addScriptTag({ content: AXE });
  const violations = await page.evaluate(async () => {
    const result = await window.axe.run(document, { resultTypes: ["violations"] });
    return result.violations.map((v) => ({ id: v.id, impact: v.impact, targets: v.nodes.slice(0, 5).map((n) => n.target.join(" ")) }));
  });
  for (const v of violations.filter((x) => x.impact === "moderate" || x.impact === "minor")) {
    console.log(`info - axe ${name}: ${v.impact} ${v.id} at ${v.targets.join(", ")}`);
  }
  const blocking = violations.filter((x) => x.impact === "serious" || x.impact === "critical");
  check(blocking.length === 0, `axe ${name}: no serious or critical violations ${blocking.length ? JSON.stringify(blocking) : ""}`);
  await shot(page, name);
}

async function register(page, name, email, password) {
  await page.goto(`${WEB}/register`);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Username").fill(name);
  await page.getByLabel(/^Password/).fill(password);
  await page.getByLabel("Confirm password").fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
}

async function signInAdmin(page) {
  await register(page, "admin", "admin@e2e.test", ADMIN_PASSWORD);
  const welcome = page.getByRole("heading", { name: "Welcome, admin" });
  // On a database an earlier run used, the account exists; the email is checked before the username.
  const taken = page.getByText(/^(This username is taken|An account with this email already exists)\.$/);
  await welcome.or(taken).waitFor();
  if (await welcome.isVisible()) return;
  await page.goto(`${WEB}/signin`);
  await page.getByLabel("Email").fill("admin@e2e.test");
  await page.getByLabel("Password").fill(ADMIN_PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await welcome.waitFor();
}

const browser = await chromium.launch();
try {
  // A normal user: connect info on the profile, no admin link, no admin data.
  const user = await (await browser.newContext({ viewport: WIDE, bypassCSP: true })).newPage();
  const name = `Jab_${stamp}`;
  await register(user, name, `jab_${stamp}@example.com`, "jabber-user-pass-1");
  await user.getByRole("heading", { name: `Welcome, ${name}` }).waitFor();
  await user.goto(`${WEB}/profile`);
  const section = user.getByRole("region", { name: "Jabber (XMPP)" });
  await section.waitFor();
  check((await section.textContent()).includes(`jab_${stamp}@chat-a.test`), "profile shows the lowercased JID");
  check((await section.textContent()).includes("port 5222"), "profile shows the client port");
  await audit(user, "profile");
  check((await user.getByRole("link", { name: "Jabber" }).count()) === 0, "no Jabber admin link for a normal user");
  await user.goto(`${WEB}/admin/jabber`);
  await user.getByText("Only site admins can see this page.").waitFor();
  check(true, "admin page refuses a normal user");

  // The site admin: link in the top menu, connection dashboard, federation traffic.
  const admin = await (await browser.newContext({ viewport: WIDE, bypassCSP: true })).newPage();
  await signInAdmin(admin);
  await admin.getByRole("link", { name: "Jabber" }).click();
  await admin.getByRole("heading", { name: /Jabber admin/ }).waitFor();
  await admin.getByRole("heading", { name: /Jabber clients \(\d+\)/ }).waitFor();
  const clients = Number((await admin.getByRole("heading", { name: /Jabber clients/ }).textContent()).match(/\((\d+)\)/)[1]);
  console.log(`info - ${clients} Jabber client(s) connected`);
  check(await admin.getByRole("heading", { name: /Server-to-server connections/ }).isVisible(), "dashboard lists s2s connections");
  await audit(admin, "admin-connections");
  await admin.getByRole("tab", { name: "Federation" }).click();
  await admin.getByRole("heading", { name: "Federation traffic" }).waitFor();
  const table = admin.getByRole("table", { name: "Federation traffic per peer server" });
  if (await table.count()) {
    check((await table.textContent()).includes("chat-b.test"), "federation table lists the peer chat-b.test");
  } else {
    console.log("info - no federation traffic yet (run loadtest.xmpp_check first for rows)");
  }
  await audit(admin, "admin-federation");
} finally {
  await browser.close();
}
