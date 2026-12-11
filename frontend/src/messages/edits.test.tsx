// S02d UI tests: an edit is never undone by a history page that was fetched before it. A page that was in
// flight while a `message_updated` / `message_deleted` frame or the reader's own edit arrived must not bring
// back the old text or the old quote (2.5.4 edited indicator, 2.5.3 reply quote, 4.2 reload and infinite scroll).
import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Message } from "../api/messages";
import type { Member, Room } from "../api/rooms";
import { ALICE, renderApp, stubApi, type Handler, type Reply } from "../test/fakeApi";
import { FakeWebSocket } from "../test/fakeWebSocket";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  FakeWebSocket.reset();
});

const ME = { id: ALICE.id, username: ALICE.username };
const BOB = { id: 2, username: "bob" };
const ROOM_HISTORY = "/api/rooms/10/messages";
const DIALOG_HISTORY = "/api/dialogs/2/messages";
const newest = (base: string) => `${base}?limit=50`;
const before = (base: string, id: number) => `${base}?limit=50&before=${id}`;

/** The frame's edit time; the held pages carry an older copy unless a test says otherwise. */
const FRAME_EDIT = "2026-12-10T12:30:00Z";

const ROOM: Room = {
  id: 10,
  name: "engineering",
  description: "",
  visibility: "public",
  owner: BOB,
  member_count: 2,
  created_at: "2026-12-10T10:00:00Z",
  my_role: "member",
};

const MEMBERS: Member[] = [
  { id: BOB.id, username: "bob", role: "owner", joined_at: "2026-12-10T10:00:00Z" },
  { id: ALICE.id, username: "alice", role: "member", joined_at: "2026-12-10T10:01:00Z" },
];

function msg(id: number, overrides: Partial<Message> = {}): Message {
  return {
    id,
    room_id: 10,
    author: BOB,
    text: `message ${id}`,
    created_at: "2026-12-10T10:21:00Z",
    edited_at: null,
    reply_to: null,
    attachment: null,
    ...overrides,
  };
}

function range(from: number, to: number): number[] {
  return Array.from({ length: to - from + 1 }, (_, i) => from + i);
}

/** The server's history, paged like `GET .../messages?limit=&before=` (docs/api.md M04). */
class FakeHistory {
  messages: Message[];

  constructor(messages: Message[]) {
    this.messages = messages;
  }

  page(beforeId: number | null): { items: Message[]; has_more: boolean } {
    const older = this.messages
      .filter((m) => beforeId === null || m.id < beforeId)
      .sort((a, b) => a.id - b.id);
    const items = older.slice(-50);
    return { items, has_more: older.length > items.length };
  }
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

function deferred(): { promise: Promise<Response>; resolve: (r: Response) => void } {
  let resolve: (r: Response) => void = () => {};
  const promise = new Promise<Response>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

/** Serves the history of `base`; `hold(url)` may return a pending answer instead. Returns the URLs requested. */
function serveHistory(
  fetchMock: ReturnType<typeof stubApi>,
  base: string,
  history: FakeHistory,
  hold: (url: string) => Promise<Response> | undefined,
): string[] {
  const requested: string[] = [];
  const fallback = fetchMock.getMockImplementation();
  const pattern = new RegExp(`^${base.replace(/[/]/g, "\\/")}\\?limit=50(?:&before=(\\d+))?$`);
  fetchMock.mockImplementation((input, init) => {
    const url = String(input);
    const match = pattern.exec(url);
    if (match && (init?.method ?? "GET") === "GET") {
      requested.push(url);
      const custom = hold(url);
      if (custom) return custom;
      return Promise.resolve(json(history.page(match[1] === undefined ? null : Number(match[1]))));
    }
    return fallback ? fallback(input, init) : Promise.reject(new Error("no fetch"));
  });
  return requested;
}

type Routes = Record<string, Handler | Reply>;

/**
 * A history request that the test holds: `arm(url)` makes the next request for `url` wait until `release`.
 * `requested` lists every history URL asked for, in order.
 */
type Held = {
  requested: string[];
  arm: (url: string) => void;
  release: (body: unknown) => Promise<void>;
};

function holder(): { hold: (url: string) => Promise<Response> | undefined; control: Omit<Held, "requested"> } {
  let armed: string | null = null;
  let pending = deferred();
  return {
    hold: (url) => {
      if (armed !== null && url === armed) {
        armed = null;
        return pending.promise;
      }
      return undefined;
    },
    control: {
      arm: (url) => {
        armed = url;
        pending = deferred();
      },
      release: async (body) => {
        await act(async () => pending.resolve(json(body)));
      },
    },
  };
}

function roomApi(history: FakeHistory, extra: Routes = {}): Held {
  const { hold, control } = holder();
  const fetchMock = stubApi({
    "GET /api/auth/me": { status: 200, body: ALICE },
    "GET /api/rooms/mine": { status: 200, body: [ROOM] },
    "GET /api/invitations": { status: 200, body: [] },
    "GET /api/rooms/10": { status: 200, body: ROOM },
    "GET /api/rooms/10/members": { status: 200, body: MEMBERS },
    ...extra,
  });
  return { requested: serveHistory(fetchMock, ROOM_HISTORY, history, hold), ...control };
}

function dialogApi(history: FakeHistory): Held {
  const { hold, control } = holder();
  const fetchMock = stubApi({
    "GET /api/auth/me": { status: 200, body: ALICE },
    "GET /api/rooms/mine": { status: 200, body: [] },
    "GET /api/invitations": { status: 200, body: [] },
    "GET /api/friends": { status: 200, body: [{ user: BOB, since: "2026-12-10T10:00:00Z" }] },
    "GET /api/friend-requests": { status: 200, body: { incoming: [], outgoing: [] } },
    "GET /api/user-bans": { status: 200, body: [] },
    "GET /api/dialogs": { status: 200, body: [] },
    "GET /api/dialogs/2": { status: 200, body: { peer: BOB, state: "active", last_message_id: 5 } },
  });
  return { requested: serveHistory(fetchMock, DIALOG_HISTORY, history, hold), ...control };
}

async function socketReady() {
  await waitFor(() => expect(FakeWebSocket.instances.length).toBeGreaterThan(0));
  const socket = FakeWebSocket.latest();
  act(() => {
    socket.serverOpen();
    socket.serverSend({ type: "ready", user_id: ALICE.id, presence: [{ user_id: ALICE.id, status: "online" }] });
  });
  return socket;
}

/** Another `ready` on the open socket: what the client sees after each reconnect. */
function readyAgain(socket: FakeWebSocket) {
  act(() => {
    socket.serverSend({ type: "ready", user_id: ALICE.id, presence: [{ user_id: ALICE.id, status: "online" }] });
  });
}

/** Lets pending fetches and renders settle, for asserting that something did NOT change. */
async function settle() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 50));
  });
}

function item(text: string): HTMLElement {
  const li = screen.getByText(text).closest("li");
  if (!li) throw new Error(`no message item for ${text}`);
  return li;
}

async function shownIds(): Promise<number[]> {
  const list = await screen.findByRole("list", { name: "Messages" });
  return within(list)
    .getAllByRole("listitem")
    .map((li) => Number(li.getAttribute("data-message-id")));
}

/** Opens the chat, connects the socket, then starts a reconnect reload whose newest page is held. */
async function openAndHoldReload(held: Held, base: string, path: string, newestText: string) {
  renderApp(path);
  await screen.findByText(newestText);
  const socket = await socketReady();
  await settle();
  held.arm(newest(base));
  const count = held.requested.length;
  readyAgain(socket);
  await waitFor(() => expect(held.requested.slice(count)).toEqual([newest(base)]));
  return socket;
}

describe("edits survive a reconnect reload that was in flight (2.5.4, 4.2)", { timeout: 20_000 }, () => {
  it("2.5.4: room: a message_updated frame during the held reload keeps its text and the edited indicator", async () => {
    const history = new FakeHistory(range(1, 5).map((id) => msg(id)));
    const held = roomApi(history);
    const socket = await openAndHoldReload(held, ROOM_HISTORY, "/rooms/10", "message 5");
    const stale = history.page(null); // message 3 unedited

    act(() =>
      socket.serverSend({
        type: "message_updated",
        message: msg(3, { text: "edited during the reload", edited_at: FRAME_EDIT }),
      }),
    );
    expect(await screen.findByText("edited during the reload")).toBeInTheDocument();

    await held.release(stale);
    await settle();
    await settle();
    expect(screen.queryByText("message 3")).not.toBeInTheDocument();
    expect(screen.getByText("edited during the reload")).toBeInTheDocument();
    expect(item("edited during the reload")).toHaveTextContent("(edited)");
    expect(await shownIds()).toEqual(range(1, 5));
  });

  it("2.5.4: dialog: a message_updated frame during the held reload keeps its text and the edited indicator", async () => {
    const dm = (id: number, overrides: Partial<Message> = {}) =>
      msg(id, { room_id: null, text: `dm ${id}`, ...overrides });
    const history = new FakeHistory(range(1, 5).map((id) => dm(id)));
    const held = dialogApi(history);
    const socket = await openAndHoldReload(held, DIALOG_HISTORY, "/dialogs/2", "dm 5");
    const stale = history.page(null);

    act(() =>
      socket.serverSend({
        type: "message_updated",
        message: dm(3, { text: "dm edited during the reload", edited_at: FRAME_EDIT }),
        peer_id: BOB.id,
      }),
    );
    expect(await screen.findByText("dm edited during the reload")).toBeInTheDocument();

    await held.release(stale);
    await settle();
    await settle();
    expect(screen.queryByText("dm 3")).not.toBeInTheDocument();
    expect(screen.getByText("dm edited during the reload")).toBeInTheDocument();
    expect(item("dm edited during the reload")).toHaveTextContent("(edited)");
    expect(await shownIds()).toEqual(range(1, 5));
  });

  it("2.5.4: an edit during a multi-page reload, held on its older page, stays", async () => {
    const history = new FakeHistory(range(1, 120).map((id) => msg(id)));
    const held = roomApi(history);
    renderApp("/rooms/10");
    await screen.findByText("message 120");
    const socket = await socketReady();
    await settle();
    const button = await screen.findByRole("button", { name: "Load older messages" });
    await waitFor(() => expect(button).toBeEnabled());
    await userEvent.setup().click(button);
    await screen.findByText("message 21");

    held.arm(before(ROOM_HISTORY, 71));
    const stale = history.page(71); // message 40 unedited
    readyAgain(socket);
    await waitFor(() => expect(held.requested.at(-1)).toBe(before(ROOM_HISTORY, 71)));
    act(() =>
      socket.serverSend({
        type: "message_updated",
        message: msg(40, { text: "edited during the second page", edited_at: FRAME_EDIT }),
      }),
    );
    expect(await screen.findByText("edited during the second page")).toBeInTheDocument();

    await held.release(stale);
    await settle();
    await settle();
    expect(screen.queryByText("message 40")).not.toBeInTheDocument();
    expect(item("edited during the second page")).toHaveTextContent("(edited)");
    expect(await shownIds()).toEqual(range(21, 120));
  });

  it("2.5.4: a page copy edited later than the frame wins over the frame", async () => {
    const history = new FakeHistory(range(1, 5).map((id) => msg(id)));
    const held = roomApi(history);
    const socket = await openAndHoldReload(held, ROOM_HISTORY, "/rooms/10", "message 5");

    act(() =>
      socket.serverSend({
        type: "message_updated",
        message: msg(3, { text: "older edit from the frame", edited_at: FRAME_EDIT }),
      }),
    );
    expect(await screen.findByText("older edit from the frame")).toBeInTheDocument();

    const page = history.page(null);
    const newer = {
      ...page,
      items: page.items.map((m) =>
        m.id === 3 ? { ...m, text: "newer edit from the page", edited_at: "2026-12-10T12:45:00Z" } : m,
      ),
    };
    await held.release(newer);
    expect(await screen.findByText("newer edit from the page")).toBeInTheDocument();
    await settle();
    expect(screen.queryByText("older edit from the frame")).not.toBeInTheDocument();
    expect(item("newer edit from the page")).toHaveTextContent("(edited)");
  });

  it("2.5.4: the reader's own edit made during the held reload stays", async () => {
    const history = new FakeHistory([
      ...range(1, 2).map((id) => msg(id)),
      msg(3, { author: ME, text: "teh typo" }),
      ...range(4, 5).map((id) => msg(id)),
    ]);
    const held = roomApi(history, {
      "PATCH /api/rooms/10/messages/3": {
        status: 200,
        body: msg(3, { author: ME, text: "the typo", edited_at: FRAME_EDIT }),
      },
    });
    await openAndHoldReload(held, ROOM_HISTORY, "/rooms/10", "message 5");
    const stale = history.page(null); // still "teh typo", unedited

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /Actions for message from alice/ }));
    await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
    const field = screen.getByRole("textbox", { name: "Edit message" });
    await user.clear(field);
    await user.type(field, "the typo{Enter}");
    expect(await screen.findByText("the typo")).toBeInTheDocument();

    await held.release(stale);
    await settle();
    await settle();
    expect(screen.queryByText("teh typo")).not.toBeInTheDocument();
    expect(screen.getByText("the typo")).toBeInTheDocument();
    expect(item("the typo")).toHaveTextContent("(edited)");
  });
});

describe("edits survive an older page that was in flight (2.5.4, 4.2 infinite scroll)", { timeout: 20_000 }, () => {
  /** Opens a room with 1..60 (newest page 11..60) and clicks Load older with the older page held. */
  async function openAndHoldOlder(history: FakeHistory) {
    const held = roomApi(history);
    renderApp("/rooms/10");
    await screen.findByText("message 60");
    const socket = await socketReady();
    await settle();
    held.arm(before(ROOM_HISTORY, 11));
    const button = await screen.findByRole("button", { name: "Load older messages" });
    await waitFor(() => expect(button).toBeEnabled());
    await userEvent.setup().click(button);
    await waitFor(() => expect(held.requested.at(-1)).toBe(before(ROOM_HISTORY, 11)));
    return { held, socket };
  }

  it("2.5.4: a message_updated frame for a message of the held older page shows the frame's text once loaded", async () => {
    const history = new FakeHistory(range(1, 60).map((id) => msg(id)));
    const { held, socket } = await openAndHoldOlder(history);
    const stale = history.page(11); // 1..10, message 5 unedited

    act(() =>
      socket.serverSend({
        type: "message_updated",
        message: msg(5, { text: "edited while loading older", edited_at: FRAME_EDIT }),
      }),
    );
    await settle();
    // Not loaded yet, so not inserted out of place.
    expect(screen.queryByText("edited while loading older")).not.toBeInTheDocument();

    await held.release(stale);
    expect(await screen.findByText("message 1")).toBeInTheDocument();
    await settle();
    expect(screen.queryByText("message 5")).not.toBeInTheDocument();
    expect(screen.getByText("edited while loading older")).toBeInTheDocument();
    expect(item("edited while loading older")).toHaveTextContent("(edited)");
    expect(await shownIds()).toEqual(range(1, 60));
  });

  it("2.5.3: a reply in the held older page quotes the text of an edit that arrived meanwhile", async () => {
    const history = new FakeHistory(
      range(1, 60).map((id) =>
        id === 8
          ? msg(8, { text: "the reply", reply_to: { id: 4, author: BOB, text: "message 4", attachment_name: null } })
          : msg(id),
      ),
    );
    const { held, socket } = await openAndHoldOlder(history);
    const stale = history.page(11);

    act(() =>
      socket.serverSend({
        type: "message_updated",
        message: msg(4, { text: "quoted, edited", edited_at: FRAME_EDIT }),
      }),
    );
    await held.release(stale);
    expect(await screen.findByText("the reply")).toBeInTheDocument();
    await settle();
    expect(within(item("the reply")).getByLabelText("Quoted message from bob")).toHaveTextContent("quoted, edited");
    expect(within(item("the reply")).getByLabelText("Quoted message from bob")).not.toHaveTextContent("message 4");
  });
});

describe("reply quotes survive a reconnect reload that was in flight (2.5.3, 4.2)", { timeout: 20_000 }, () => {
  const withReply = () =>
    new FakeHistory([
      ...range(1, 4).map((id) => msg(id)),
      msg(5, { text: "the reply", reply_to: { id: 2, author: BOB, text: "message 2", attachment_name: null } }),
    ]);

  it("2.5.3: a reply quoting a message edited during the held reload shows the new quoted text", async () => {
    const history = withReply();
    const held = roomApi(history);
    const socket = await openAndHoldReload(held, ROOM_HISTORY, "/rooms/10", "the reply");
    const stale = history.page(null); // the quote still says "message 2"

    act(() =>
      socket.serverSend({
        type: "message_updated",
        message: msg(2, { text: "quoted, edited", edited_at: FRAME_EDIT }),
      }),
    );
    expect(await screen.findAllByText("quoted, edited")).toHaveLength(2); // the message and its quote

    await held.release(stale);
    await settle();
    await settle();
    const quote = within(item("the reply")).getByLabelText("Quoted message from bob");
    expect(quote).toHaveTextContent("quoted, edited");
    expect(quote).not.toHaveTextContent("message 2");
    expect(screen.queryByText("message 2")).not.toBeInTheDocument();
  });

  it("2.5.3: a reply quoting a message deleted during the held reload loses its quote", async () => {
    const history = withReply();
    const held = roomApi(history);
    const socket = await openAndHoldReload(held, ROOM_HISTORY, "/rooms/10", "the reply");
    const stale = history.page(null); // still holds message 2 and the quote of it

    act(() => socket.serverSend({ type: "message_deleted", room_id: 10, peer_id: null, message_id: 2 }));
    await waitFor(() => expect(screen.queryByText("message 2")).not.toBeInTheDocument());
    expect(within(item("the reply")).queryByLabelText(/Quoted message/)).not.toBeInTheDocument();

    await held.release(stale);
    await settle();
    await settle();
    expect(screen.queryByText("message 2")).not.toBeInTheDocument();
    expect(within(item("the reply")).queryByLabelText(/Quoted message/)).not.toBeInTheDocument();
    expect(await shownIds()).toEqual([1, 3, 4, 5]);
  });
});

describe("a reconnect reload brings what the server has now, not edits remembered before it (2.5.3, 4.2)", { timeout: 20_000 }, () => {
  const quoteOf4 = (text: string) => ({ id: 4, author: BOB, text, attachment_name: null });
  /** Room 1..60 (newest page 11..60 loaded); message 50 replies to 4, which is not loaded. */
  const withReplyTo4 = () =>
    new FakeHistory(
      range(1, 60).map((id) => (id === 50 ? msg(50, { text: "the reply", reply_to: quoteOf4("message 4") }) : msg(id))),
    );

  it("2.5.3: an edit missed while offline replaces a quote that an earlier live edit set", async () => {
    const history = withReplyTo4();
    roomApi(history);
    renderApp("/rooms/10");
    await screen.findByText("the reply");
    const socket = await socketReady();
    await settle();

    const v2 = msg(4, { text: "v2", edited_at: FRAME_EDIT });
    act(() => socket.serverSend({ type: "message_updated", message: v2 }));
    await waitFor(() =>
      expect(within(item("the reply")).getByLabelText("Quoted message from bob")).toHaveTextContent("v2"),
    );

    // Edited again while the socket was down: that frame is lost; the server's reply quotes "v3".
    history.messages = history.messages.map((m) =>
      m.id === 4
        ? msg(4, { text: "v3", edited_at: "2026-12-10T12:45:00Z" })
        : m.id === 50
          ? { ...m, reply_to: quoteOf4("v3") }
          : m,
    );
    readyAgain(socket);
    await waitFor(() =>
      expect(within(item("the reply")).getByLabelText("Quoted message from bob")).toHaveTextContent("v3"),
    );
    await settle();
    expect(within(item("the reply")).getByLabelText("Quoted message from bob")).not.toHaveTextContent("v2");
  });

  it("2.5.3: a quoted message deleted while offline loses its quote even if the reply was edited live", async () => {
    const history = withReplyTo4();
    roomApi(history);
    renderApp("/rooms/10");
    await screen.findByText("the reply");
    const socket = await socketReady();
    await settle();

    const edited = msg(50, { text: "the reply, edited", reply_to: quoteOf4("message 4"), edited_at: FRAME_EDIT });
    act(() => socket.serverSend({ type: "message_updated", message: edited }));
    await screen.findByText("the reply, edited");

    // Message 4 deleted while the socket was down: the server's reply no longer quotes it.
    history.messages = history.messages
      .filter((m) => m.id !== 4)
      .map((m) => (m.id === 50 ? { ...edited, reply_to: null } : m));
    readyAgain(socket);
    await waitFor(() =>
      expect(within(item("the reply, edited")).queryByLabelText(/Quoted message/)).not.toBeInTheDocument(),
    );
    await settle();
    expect(screen.queryByText("message 4")).not.toBeInTheDocument();
  });
});
