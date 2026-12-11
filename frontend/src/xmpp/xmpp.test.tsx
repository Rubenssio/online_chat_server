// S01 Jabber UI (requirement 6): connect info on the profile, admin link for site admins, the connection
// dashboard and federation traffic. Contract: docs/api.md, section S01.
// S02b (PR #26 review follow-ups): no stale snapshot after a racing refresh, polling stops on 401, one-state
// pause button, one shared `GET /api/xmpp` request.
import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { XmppStatus } from "../api/xmpp";
import { ALICE, renderApp, stubApi, type Handler, type Reply } from "../test/fakeApi";
import { FakeWebSocket } from "../test/fakeWebSocket";
import { rates } from "./rates";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
  FakeWebSocket.reset();
  localStorage.clear();
});

const STATUS_KEY = "GET /api/admin/xmpp/status";
const INFO_KEY = "GET /api/xmpp";

/** How many times fetch was called for `key` ("METHOD path"). */
function countCalls(fetchMock: ReturnType<typeof stubApi>, key: string): number {
  return fetchMock.mock.calls.filter(([input, init]) => `${init?.method ?? "GET"} ${String(input)}` === key).length;
}

/** A reply the test releases by hand. */
function heldReply(): { promise: Promise<Reply>; release: (reply: Reply) => void } {
  let release: (reply: Reply) => void = () => undefined;
  const promise = new Promise<Reply>((resolve) => {
    release = resolve;
  });
  return { promise, release };
}

/** Lets pending promises and React updates settle (one macrotask), with real or fake timers. */
async function settle(): Promise<void> {
  await act(async () => {
    if (vi.isFakeTimers()) await vi.advanceTimersByTimeAsync(0);
    else await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

async function advance(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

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

// A later snapshot that differs visibly from STATUS (other domain, other client).
const NEWER: XmppStatus = {
  ...STATUS,
  domain: "chat-new.test",
  now: "2026-12-11T10:00:05Z",
  clients: [
    { jid: "carol@chat-new.test/phone", ip: "172.18.0.9", secure: true, connected_at: "2026-12-11T10:00:01Z", idle: false },
  ],
};

function signedIn(isAdmin: boolean, status: Handler | Reply = { status: 200, body: STATUS }) {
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

  it("is requested once although the header and the profile both need it (S02b, 6)", async () => {
    const fetchMock = signedIn(true);
    renderApp("/profile");
    await screen.findByRole("region", { name: "Jabber (XMPP)" });
    await screen.findByRole("link", { name: "Jabber" });
    await settle();
    expect(countCalls(fetchMock, INFO_KEY)).toBe(1);
  });

  it("is requested once for a non-admin on the profile page (S02b, 6)", async () => {
    const fetchMock = signedIn(false);
    renderApp("/profile");
    await screen.findByRole("region", { name: "Jabber (XMPP)" });
    await settle();
    expect(countCalls(fetchMock, INFO_KEY)).toBe(1);
  });
});

describe("admin link", () => {
  it("is shown to site admins", async () => {
    signedIn(true);
    renderApp("/");
    expect(await screen.findByRole("link", { name: "Jabber" })).toBeTruthy();
  });

  it("is not shown to other users", async () => {
    const fetchMock = signedIn(false);
    renderApp("/");
    await screen.findByRole("link", { name: "Contacts" });
    // Wait until the info request was made and its answer has been handled, then check.
    await waitFor(() => expect(countCalls(fetchMock, INFO_KEY)).toBeGreaterThan(0));
    const index = fetchMock.mock.calls.findIndex(([input, init]) => `${init?.method ?? "GET"} ${String(input)}` === INFO_KEY);
    const answer = fetchMock.mock.results[index];
    await act(async () => {
      if (answer?.type === "return") await answer.value;
    });
    await settle();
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

describe("Jabber admin page refresh (S02b)", () => {
  /** Status handler answering from `replies` in order, then `rest` for every later request. */
  function inOrder(replies: (Reply | Promise<Reply>)[], rest: Reply): Handler {
    let n = 0;
    return () => replies[n++] ?? rest;
  }

  it("keeps a newer manual refresh when the older first request answers late", async () => {
    const first = heldReply();
    const fetchMock = signedIn(true, inOrder([first.promise], { status: 200, body: NEWER }));
    renderApp("/admin/jabber");
    await userEvent.click(await screen.findByRole("button", { name: "Refresh now" }));
    await screen.findByText("carol@chat-new.test/phone");
    expect(countCalls(fetchMock, STATUS_KEY)).toBe(2);

    first.release({ status: 200, body: STATUS });
    await settle();
    await settle();
    expect(screen.getByText("carol@chat-new.test/phone")).toBeTruthy();
    expect(screen.queryByText("bob@chat-a.test/laptop")).toBeNull();
  });

  it("keeps a manual refresh when a racing auto-refresh answers after it", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
    const auto = heldReply();
    const fetchMock = signedIn(true, inOrder([{ status: 200, body: STATUS }, auto.promise], { status: 200, body: NEWER }));
    renderApp("/admin/jabber");
    await screen.findByText("bob@chat-a.test/laptop");
    const before = countCalls(fetchMock, STATUS_KEY);
    await advance(5000);
    await waitFor(() => expect(countCalls(fetchMock, STATUS_KEY)).toBe(before + 1));

    await user.click(screen.getByRole("button", { name: "Refresh now" }));
    await screen.findByText("carol@chat-new.test/phone");

    auto.release({ status: 200, body: STATUS });
    await settle();
    await settle();
    expect(screen.getByText("carol@chat-new.test/phone")).toBeTruthy();
    expect(screen.queryByText("bob@chat-a.test/laptop")).toBeNull();
  });

  it("stops polling and says the session ended on 401", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fetchMock = signedIn(true, { status: 401, body: { detail: "not_authenticated" } });
    renderApp("/admin/jabber");
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("Your session has ended"));
    const after = countCalls(fetchMock, STATUS_KEY);
    expect(after).toBeGreaterThan(0);
    await advance(5000);
    await advance(6000);
    expect(countCalls(fetchMock, STATUS_KEY)).toBe(after);
  });

  it("resumes polling when a manual refresh succeeds after a 401", async () => {
    let ended = true;
    signedIn(true, () => (ended ? { status: 401, body: { detail: "not_authenticated" } } : { status: 200, body: STATUS }));
    renderApp("/admin/jabber");
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("Your session has ended"));
    expect(screen.getByRole("button", { name: "Pause auto-refresh" })).toBeDisabled();
    ended = false;
    await userEvent.click(screen.getByRole("button", { name: "Refresh now" }));
    await screen.findByText("bob@chat-a.test/laptop");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("button", { name: "Pause auto-refresh" })).toBeEnabled();
    expect(screen.getByText(/Refreshes every 5 seconds/)).toBeTruthy();
  });

  it("keeps polling while the Jabber server is unreachable (503)", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fetchMock = signedIn(true, { status: 503, body: { detail: "xmpp_unavailable" } });
    renderApp("/admin/jabber");
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("Jabber server is not reachable"));
    const after = countCalls(fetchMock, STATUS_KEY);
    await advance(5000);
    await waitFor(() => expect(countCalls(fetchMock, STATUS_KEY)).toBeGreaterThan(after));
  });

  it("has one pause button whose name tells its state, without aria-pressed", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
    const fetchMock = signedIn(true);
    renderApp("/admin/jabber");
    await screen.findByText("bob@chat-a.test/laptop");

    const pause = screen.getByRole("button", { name: "Pause auto-refresh" });
    expect(pause).not.toHaveAttribute("aria-pressed");
    expect(screen.queryByRole("button", { name: "Resume auto-refresh" })).toBeNull();
    await user.click(pause);

    const resume = await screen.findByRole("button", { name: "Resume auto-refresh" });
    expect(resume).not.toHaveAttribute("aria-pressed");
    expect(screen.queryByRole("button", { name: "Pause auto-refresh" })).toBeNull();

    // Paused: the interval makes no requests.
    const paused = countCalls(fetchMock, STATUS_KEY);
    await advance(5000);
    await advance(6000);
    expect(countCalls(fetchMock, STATUS_KEY)).toBe(paused);

    // Resumed: polling starts again.
    await user.click(resume);
    expect(await screen.findByRole("button", { name: "Pause auto-refresh" })).not.toHaveAttribute("aria-pressed");
    await advance(5000);
    await waitFor(() => expect(countCalls(fetchMock, STATUS_KEY)).toBeGreaterThan(paused));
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
