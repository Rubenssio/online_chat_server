// S01 Jabber UI (requirement 6): connect info on the profile, admin link for site admins, the connection
// dashboard and federation traffic. Contract: docs/api.md, section S01.
import { cleanup, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { XmppStatus } from "../api/xmpp";
import { ALICE, renderApp, stubApi, type Reply } from "../test/fakeApi";
import { FakeWebSocket } from "../test/fakeWebSocket";
import { rates } from "./rates";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  FakeWebSocket.reset();
  localStorage.clear();
});

const INFO = { domain: "chat-a.test", jid: "alice@chat-a.test", client_host: "localhost", client_port: 5222 };

const STATUS: XmppStatus = {
  domain: "chat-a.test",
  started_at: "2026-12-11T09:00:00Z",
  now: "2026-12-11T10:00:00Z",
  clients: [
    { jid: "bob@chat-a.test/laptop", ip: "172.18.0.1", secure: true, connected_at: "2026-12-11T09:30:00Z", idle: false },
  ],
  servers: [
    { direction: "out", remote: "chat-b.test", secure: true, authenticated: true, connected_at: null },
    { direction: "in", remote: "chat-b.test", secure: true, authenticated: true, connected_at: null },
  ],
  traffic: [
    {
      remote: "chat-b.test",
      stanzas_in: 12,
      stanzas_out: 14,
      messages_in: 10,
      messages_out: 11,
      bytes_in: 2048,
      bytes_out: 4096,
      connections_in: 1,
      connections_out: 1,
      last_activity: "2026-12-11T09:59:00Z",
    },
  ],
};

function signedIn(isAdmin: boolean, status: Reply = { status: 200, body: STATUS }) {
  return stubApi({
    "GET /api/auth/me": { status: 200, body: ALICE },
    "GET /api/rooms/mine": { status: 200, body: [] },
    "GET /api/invitations": { status: 200, body: [] },
    "GET /api/health": { status: 200, body: { status: "ok", database: "ok" } },
    "GET /api/xmpp": { status: 200, body: { ...INFO, is_admin: isAdmin } },
    "GET /api/admin/xmpp/status": status,
  });
}

describe("Jabber connect info", () => {
  it("shows the JID and server on the profile page", async () => {
    signedIn(false);
    renderApp("/profile");
    const section = await screen.findByRole("region", { name: "Jabber (XMPP)" });
    expect(within(section).getByText("alice@chat-a.test")).toBeTruthy();
    expect(within(section).getByText(/localhost, port 5222/)).toBeTruthy();
  });

  it("leaves the section out when the info cannot be loaded", async () => {
    stubApi({
      "GET /api/auth/me": { status: 200, body: ALICE },
      "GET /api/rooms/mine": { status: 200, body: [] },
      "GET /api/invitations": { status: 200, body: [] },
    });
    renderApp("/profile");
    await screen.findByRole("heading", { name: "Profile" });
    expect(screen.queryByRole("region", { name: "Jabber (XMPP)" })).toBeNull();
  });
});

describe("admin link", () => {
  it("is shown to site admins", async () => {
    signedIn(true);
    renderApp("/");
    expect(await screen.findByRole("link", { name: "Jabber" })).toBeTruthy();
  });

  it("is not shown to other users", async () => {
    signedIn(false);
    renderApp("/");
    await screen.findByRole("link", { name: "Contacts" });
    // Give the info request time to land, then check.
    await screen.findByText(/Welcome, alice/);
    expect(screen.queryByRole("link", { name: "Jabber" })).toBeNull();
  });
});

describe("Jabber admin page", () => {
  it("lists client and server connections", async () => {
    signedIn(true);
    renderApp("/admin/jabber");
    const clients = await screen.findByRole("table", { name: "Connected Jabber clients" });
    expect(within(clients).getByText("bob@chat-a.test/laptop")).toBeTruthy();
    expect(within(clients).getByText("172.18.0.1")).toBeTruthy();
    const servers = screen.getByRole("table", { name: "Server-to-server connections" });
    expect(within(servers).getByText("Incoming")).toBeTruthy();
    expect(within(servers).getByText("Outgoing")).toBeTruthy();
  });

  it("shows federation traffic per peer on the Federation tab", async () => {
    signedIn(true);
    renderApp("/admin/jabber");
    await screen.findByRole("table", { name: "Connected Jabber clients" });
    await userEvent.click(screen.getByRole("tab", { name: "Federation" }));
    const table = screen.getByRole("table", { name: "Federation traffic per peer server" });
    const row = within(table).getByRole("row", { name: /chat-b\.test/ });
    expect(within(row).getByText("10")).toBeTruthy();
    expect(within(row).getByText("11")).toBeTruthy();
    expect(within(row).getByText("2.0 KB / 4.0 KB")).toBeTruthy();
  });

  it("tells non-admins the page is for site admins", async () => {
    signedIn(false, { status: 403, body: { detail: "not_admin" } });
    renderApp("/admin/jabber");
    expect(await screen.findByText("Only site admins can see this page.")).toBeTruthy();
  });

  it("reports an unreachable Jabber server", async () => {
    signedIn(true, { status: 503, body: { detail: "xmpp_unavailable" } });
    renderApp("/admin/jabber");
    expect((await screen.findByRole("alert")).textContent).toContain("Jabber server is not reachable");
  });
});

describe("rates", () => {
  it("computes messages per second between two snapshots", () => {
    const first = STATUS.traffic[0];
    if (!first) throw new Error("fixture");
    const later: XmppStatus = {
      ...STATUS,
      now: "2026-12-11T10:00:10Z",
      traffic: [{ ...first, messages_in: 30, messages_out: 16 }],
    };
    const r = rates(STATUS, later).get("chat-b.test");
    expect(r).toEqual({ messagesIn: 2, messagesOut: 0.5 });
  });

  it("is empty for the first snapshot or a counter reset", () => {
    expect(rates(null, STATUS).size).toBe(0);
    const reset: XmppStatus = { ...STATUS, now: "2026-12-11T09:00:00Z" };
    expect(rates(STATUS, reset).size).toBe(0);
  });
});
