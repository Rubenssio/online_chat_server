// S02c UI tests: a reconnect (`ready` frame) reloads the history window the reader has loaded, not only the
// newest page, so a reader scrolled far up keeps their place (4.2 infinite scroll, no forced jump; 2.5.6).
import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Message } from "../api/messages";
import type { Member, Room } from "../api/rooms";
import {
  ALICE,
  renderApp,
  stubApi,
  type Handler,
  type Reply,
} from "../test/fakeApi";
import { FakeWebSocket } from "../test/fakeWebSocket";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  FakeWebSocket.reset();
});

const BOB = { id: 2, username: "bob" };
const ROOM_HISTORY = "/api/rooms/10/messages";
const DIALOG_HISTORY = "/api/dialogs/2/messages";
const newest = (base: string) => `${base}?limit=50`;
const before = (base: string, id: number) => `${base}?limit=50&before=${id}`;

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
  {
    id: BOB.id,
    username: "bob",
    role: "owner",
    joined_at: "2026-12-10T10:00:00Z",
  },
  {
    id: ALICE.id,
    username: "alice",
    role: "member",
    joined_at: "2026-12-10T10:01:00Z",
  },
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

/**
 * The server's history, paged like `GET .../messages?limit=&before=` in docs/api.md: the newest `pageSize`
 * messages with `id < before`, oldest first, `has_more` when older ones exist. Tests mutate `messages` to
 * simulate what happened while the socket was down. `pageSize` below 50 only keeps the page-cap test small:
 * the client must follow `has_more`, not count items.
 */
class FakeHistory {
  messages: Message[];
  readonly pageSize: number;

  constructor(messages: Message[], pageSize = 50) {
    this.messages = messages;
    this.pageSize = pageSize;
  }

  page(beforeId: number | null): { items: Message[]; has_more: boolean } {
    const older = this.messages
      .filter((m) => beforeId === null || m.id < beforeId)
      .sort((a, b) => a.id - b.id);
    const items = older.slice(-this.pageSize);
    return { items, has_more: older.length > items.length };
  }

  edit(id: number, text: string): void {
    this.messages = this.messages.map((m) =>
      m.id === id ? { ...m, text, edited_at: "2026-12-10T12:00:00Z" } : m,
    );
  }

  remove(id: number): void {
    this.messages = this.messages.filter((m) => m.id !== id);
  }

  add(message: Message): void {
    this.messages = [...this.messages, message];
  }
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status });

/**
 * Overrides the history requests of `base` with `history`. `override` may answer a request itself (by its
 * 1-based number among history requests), e.g. to hold or fail it. Returns the history URLs requested, in order.
 */
function serveHistory(
  fetchMock: ReturnType<typeof stubApi>,
  base: string,
  history: FakeHistory,
  override: (url: string, n: number) => Promise<Response> | undefined = () =>
    undefined,
): string[] {
  const requested: string[] = [];
  const fallback = fetchMock.getMockImplementation();
  const pattern = new RegExp(
    `^${base.replace(/[/]/g, "\\/")}\\?limit=50(?:&before=(\\d+))?$`,
  );
  fetchMock.mockImplementation((input, init) => {
    const url = String(input);
    const match = pattern.exec(url);
    if (match && (init?.method ?? "GET") === "GET") {
      requested.push(url);
      const custom = override(url, requested.length);
      if (custom) return custom;
      return Promise.resolve(
        json(history.page(match[1] === undefined ? null : Number(match[1]))),
      );
    }
    return fallback
      ? fallback(input, init)
      : Promise.reject(new Error("no fetch"));
  });
  return requested;
}

type Routes = Record<string, Handler | Reply>;

function roomApi(
  history: FakeHistory,
  override?: (url: string, n: number) => Promise<Response> | undefined,
) {
  const routes: Routes = {
    "GET /api/auth/me": { status: 200, body: ALICE },
    "GET /api/rooms/mine": { status: 200, body: [ROOM] },
    "GET /api/invitations": { status: 200, body: [] },
    "GET /api/rooms/10": { status: 200, body: ROOM },
    "GET /api/rooms/10/members": { status: 200, body: MEMBERS },
  };
  return serveHistory(stubApi(routes), ROOM_HISTORY, history, override);
}

async function socketReady() {
  await waitFor(() =>
    expect(FakeWebSocket.instances.length).toBeGreaterThan(0),
  );
  const socket = FakeWebSocket.latest();
  act(() => {
    socket.serverOpen();
    socket.serverSend({
      type: "ready",
      user_id: ALICE.id,
      presence: [{ user_id: ALICE.id, status: "online" }],
    });
  });
  return socket;
}

/** Another `ready` on the open socket: what the client sees after each reconnect. */
function readyAgain(socket: FakeWebSocket) {
  act(() => {
    socket.serverSend({
      type: "ready",
      user_id: ALICE.id,
      presence: [{ user_id: ALICE.id, status: "online" }],
    });
  });
}

async function shownIds(): Promise<number[]> {
  const list = await screen.findByRole("list", { name: "Messages" });
  return within(list)
    .getAllByRole("listitem")
    .map((li) => Number(li.getAttribute("data-message-id")));
}

/** Clicks "Load older messages" and waits until the message with `expectId` is shown. */
async function loadOlder(expectId: number, text = `message ${expectId}`) {
  const button = await screen.findByRole("button", {
    name: "Load older messages",
  });
  await waitFor(() => expect(button).toBeEnabled());
  await userEvent.setup().click(button);
  await screen.findByText(text);
}

/** Lets pending fetches and renders settle, for asserting that something did NOT change. */
async function settle() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 50));
  });
}

function deferred(): {
  promise: Promise<Response>;
  resolve: (r: Response) => void;
} {
  let resolve: (r: Response) => void = () => {};
  const promise = new Promise<Response>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

describe(
  "reconnect keeps the loaded history window (4.2, 2.5.6)",
  { timeout: 20_000 },
  () => {
    it("4.2: opening a room asks only for the newest page", async () => {
      const history = new FakeHistory(range(1, 120).map((id) => msg(id)));
      const requested = roomApi(history);
      renderApp("/rooms/10");
      await screen.findByText("message 120");
      await settle();
      expect(requested).toEqual([newest(ROOM_HISTORY)]);
      await socketReady();
      await settle();
      // The first `ready` after opening may reload, but never before the first page and never older than loaded.
      expect(requested[0]).toBe(newest(ROOM_HISTORY));
      expect(requested.every((url) => url === newest(ROOM_HISTORY))).toBe(true);
      expect(await shownIds()).toEqual(range(71, 120));
    });

    it("4.2: after ready, reloads every loaded page, keeps older history, and applies offline edits, deletes and new messages", async () => {
      const history = new FakeHistory(range(1, 120).map((id) => msg(id)));
      const requested = roomApi(history);
      renderApp("/rooms/10");
      await screen.findByText("message 120");
      const socket = await socketReady();
      await settle();
      await loadOlder(21);
      expect(await shownIds()).toEqual(range(21, 120));

      // While the socket was down: one loaded message edited, one deleted, one new message.
      history.edit(30, "edited while offline");
      history.remove(100);
      history.add(msg(121, { text: "missed while offline" }));
      const before_ = requested.length;
      readyAgain(socket);

      expect(
        await screen.findByText("missed while offline"),
      ).toBeInTheDocument();
      await waitFor(() =>
        expect(screen.queryByText("message 100")).not.toBeInTheDocument(),
      );
      expect(screen.getByText("edited while offline")).toBeInTheDocument();
      expect(screen.queryByText("message 30")).not.toBeInTheDocument();
      // Older loaded pages are still there; nothing older than the loaded window was fetched.
      expect(await shownIds()).toEqual([...range(21, 99), ...range(101, 121)]);
      expect(requested.slice(before_)).toEqual([
        newest(ROOM_HISTORY),
        before(ROOM_HISTORY, 71),
      ]);

      // has_more comes from the last reloaded page; the next older page continues from its oldest id.
      await loadOlder(20);
      expect(requested.at(-1)).toBe(before(ROOM_HISTORY, 21));
      expect(await shownIds()).toEqual([...range(1, 99), ...range(101, 121)]);
      expect(
        screen.getByText("Beginning of the room history"),
      ).toBeInTheDocument();
    });

    it("4.2: a reload stops once it reaches the oldest loaded message, also when it reached it exactly", async () => {
      const history = new FakeHistory(range(1, 150).map((id) => msg(id)));
      const requested = roomApi(history);
      renderApp("/rooms/10");
      await screen.findByText("message 150");
      const socket = await socketReady();
      await settle();
      await loadOlder(51);
      await loadOlder(1);
      expect(
        screen.queryByRole("button", { name: "Load older messages" }),
      ).not.toBeInTheDocument();

      const before_ = requested.length;
      readyAgain(socket);
      await waitFor(() => expect(requested.length - before_).toBe(3));
      await settle();
      expect(requested.slice(before_)).toEqual([
        newest(ROOM_HISTORY),
        before(ROOM_HISTORY, 101),
        before(ROOM_HISTORY, 51),
      ]);
      expect(await shownIds()).toEqual(range(1, 150));
      expect(
        screen.getByText("Beginning of the room history"),
      ).toBeInTheDocument();
    });

    it("4.2: keeps a message that arrived during the reload and is newer than the reloaded pages", async () => {
      const history = new FakeHistory(range(1, 120).map((id) => msg(id)));
      const held = deferred();
      let holdNext = false;
      const requested = roomApi(history, (url) => {
        if (holdNext && url === newest(ROOM_HISTORY)) {
          holdNext = false;
          return held.promise;
        }
        return undefined;
      });
      renderApp("/rooms/10");
      await screen.findByText("message 120");
      const socket = await socketReady();
      await settle();
      await loadOlder(21);

      const snapshot = history.page(null); // the newest page as the server computed it, before 121 existed
      holdNext = true;
      const before_ = requested.length;
      readyAgain(socket);
      await waitFor(() => expect(requested.length - before_).toBe(1));
      history.add(msg(121, { text: "sent during the reload" }));
      act(() =>
        socket.serverSend({
          type: "message_created",
          message: msg(121, { text: "sent during the reload" }),
        }),
      );
      expect(
        await screen.findByText("sent during the reload"),
      ).toBeInTheDocument();

      await act(async () => held.resolve(json(snapshot)));
      await waitFor(() => expect(requested.length - before_).toBe(2));
      await settle();
      expect(screen.getByText("sent during the reload")).toBeInTheDocument();
      expect(await shownIds()).toEqual(range(21, 121));
    });

    it("4.2: a message deleted by a frame during a multi-page reload stays gone", async () => {
      const history = new FakeHistory(range(1, 120).map((id) => msg(id)));
      const held = deferred();
      let holdOlder = false;
      const requested = roomApi(history, (url) => {
        if (holdOlder && url === before(ROOM_HISTORY, 71)) {
          holdOlder = false;
          return held.promise;
        }
        return undefined;
      });
      renderApp("/rooms/10");
      await screen.findByText("message 120");
      const socket = await socketReady();
      await settle();
      await loadOlder(21);

      holdOlder = true;
      const stale = history.page(71); // still holds message 40
      readyAgain(socket);
      await waitFor(() =>
        expect(requested.at(-1)).toBe(before(ROOM_HISTORY, 71)),
      );
      history.remove(40);
      act(() =>
        socket.serverSend({
          type: "message_deleted",
          room_id: 10,
          peer_id: null,
          message_id: 40,
        }),
      );
      await waitFor(() =>
        expect(screen.queryByText("message 40")).not.toBeInTheDocument(),
      );

      await act(async () => held.resolve(json(stale)));
      await settle();
      expect(screen.queryByText("message 40")).not.toBeInTheDocument();
      expect(await shownIds()).toEqual([...range(21, 39), ...range(41, 120)]);
    });

    it("4.2: at most 20 pages per reload; older loaded messages are dropped (no gap) and Load older continues", async () => {
      // Pages of 2 messages keep this test small: 22 pages loaded = messages 7..50.
      const history = new FakeHistory(
        range(1, 50).map((id) => msg(id)),
        2,
      );
      const requested = roomApi(history);
      renderApp("/rooms/10");
      await screen.findByText("message 50");
      const socket = await socketReady();
      await settle();
      for (let oldest = 47; oldest >= 7; oldest -= 2) await loadOlder(oldest);
      expect(await shownIds()).toEqual(range(7, 50));

      const before_ = requested.length;
      readyAgain(socket);
      await waitFor(() => expect(requested.length - before_).toBe(20));
      await settle();
      const reload = requested.slice(before_);
      expect(reload).toHaveLength(20);
      expect(reload[0]).toBe(newest(ROOM_HISTORY));
      expect(reload.at(-1)).toBe(before(ROOM_HISTORY, 13));
      // The reload fetched 11..50; 7..10 would leave a gap risk, so they are dropped.
      await waitFor(async () =>
        expect(await shownIds()).toEqual(range(11, 50)),
      );

      await loadOlder(9);
      expect(requested.at(-1)).toBe(before(ROOM_HISTORY, 11));
      expect(await shownIds()).toEqual(range(9, 50));
    });

    it("4.2: messages added while offline do not pull in history the reader had not loaded", async () => {
      // Review of PR #29: new messages shift the page boundaries, so the last reloaded page reaches further back.
      const history = new FakeHistory(range(1, 120).map((id) => msg(id)));
      const requested = roomApi(history);
      renderApp("/rooms/10");
      await screen.findByText("message 120");
      const socket = await socketReady();
      await settle();
      await loadOlder(21);

      for (const id of range(121, 125))
        history.add(msg(id, { text: `missed ${id}` }));
      readyAgain(socket);
      expect(await screen.findByText("missed 125")).toBeInTheDocument();
      await settle();
      // The reload needs a third page now (76..125, 26..75, then 1..25 to reach 21); 1..20 are not shown.
      expect(await shownIds()).toEqual(range(21, 125));
      expect(screen.queryByText("message 20")).not.toBeInTheDocument();

      // "Load older" continues right below the reader's oldest message.
      const count = requested.length;
      await loadOlder(20);
      expect(requested.slice(count)).toEqual([before(ROOM_HISTORY, 21)]);
    });

    it("4.2: of two overlapping reloads only the one started last is applied", async () => {
      const history = new FakeHistory(range(1, 120).map((id) => msg(id)));
      const held = deferred();
      let holdNext = false;
      const requested = roomApi(history, (url) => {
        if (holdNext && url === newest(ROOM_HISTORY)) {
          holdNext = false;
          return held.promise;
        }
        return undefined;
      });
      renderApp("/rooms/10");
      await screen.findByText("message 120");
      const socket = await socketReady();
      await settle();
      await loadOlder(21);

      // First reload: its newest page is held, answered later with the state of that moment.
      const stale = history.page(null);
      holdNext = true;
      const before_ = requested.length;
      readyAgain(socket);
      await waitFor(() => expect(requested.length - before_).toBe(1));

      // Meanwhile the history changes and a second reload runs to the end.
      history.edit(110, "edited between the reloads");
      history.remove(115);
      readyAgain(socket);
      // The second reload starts at once (it does not wait for the first one).
      await waitFor(() =>
        expect(requested[before_ + 1]).toBe(newest(ROOM_HISTORY)),
      );
      expect(
        await screen.findByText("edited between the reloads"),
      ).toBeInTheDocument();
      await waitFor(() =>
        expect(screen.queryByText("message 115")).not.toBeInTheDocument(),
      );
      const applied = await shownIds();

      // The first reload's late answer changes nothing.
      await act(async () => held.resolve(json(stale)));
      await settle();
      await settle();
      expect(
        screen.getByText("edited between the reloads"),
      ).toBeInTheDocument();
      expect(screen.queryByText("message 110")).not.toBeInTheDocument();
      expect(screen.queryByText("message 115")).not.toBeInTheDocument();
      expect(await shownIds()).toEqual(applied);
      // Message 115 is gone, so the second page reaches back to 20; the reader had 21 as oldest and keeps it.
      expect(applied).toEqual([...range(21, 114), ...range(116, 120)]);
    });

    it("4.2: if a page of the reload fails, the list already shown stays as it was", async () => {
      const history = new FakeHistory(range(1, 120).map((id) => msg(id)));
      let failOlder = false;
      const requested = roomApi(history, (url) => {
        // Any older page: the missed message 121 shifts the page boundary (page 2 is before=72, not 71).
        if (failOlder && url.startsWith(`${ROOM_HISTORY}?limit=50&before=`)) {
          return Promise.resolve(json({ detail: "boom" }, 500));
        }
        return undefined;
      });
      renderApp("/rooms/10");
      await screen.findByText("message 120");
      const socket = await socketReady();
      await settle();
      await loadOlder(21);

      history.edit(110, "edited while offline");
      history.add(msg(121, { text: "missed while offline" }));
      failOlder = true;
      readyAgain(socket);
      await waitFor(() =>
        expect(requested.at(-1)).toBe(before(ROOM_HISTORY, 72)),
      );
      await settle();
      // The first page succeeded but is not applied on its own.
      expect(
        screen.queryByText("missed while offline"),
      ).not.toBeInTheDocument();
      expect(
        screen.queryByText("edited while offline"),
      ).not.toBeInTheDocument();
      expect(screen.getByText("message 110")).toBeInTheDocument();
      expect(await shownIds()).toEqual(range(21, 120));
    });
  },
);

describe(
  "reconnect in a personal dialog (4.2, 2.5.1)",
  { timeout: 20_000 },
  () => {
    const dm = (id: number): Message =>
      msg(id, { room_id: null, text: `dm ${id}` });

    it("4.2: reloads the loaded dialog pages after ready and keeps older history", async () => {
      const history = new FakeHistory(range(1, 70).map(dm));
      const fetchMock = stubApi({
        "GET /api/auth/me": { status: 200, body: ALICE },
        "GET /api/rooms/mine": { status: 200, body: [] },
        "GET /api/invitations": { status: 200, body: [] },
        "GET /api/friends": {
          status: 200,
          body: [{ user: BOB, since: "2026-12-10T10:00:00Z" }],
        },
        "GET /api/friend-requests": {
          status: 200,
          body: { incoming: [], outgoing: [] },
        },
        "GET /api/user-bans": { status: 200, body: [] },
        "GET /api/dialogs": { status: 200, body: [] },
        "GET /api/dialogs/2": {
          status: 200,
          body: { peer: BOB, state: "active", last_message_id: 70 },
        },
      });
      const requested = serveHistory(fetchMock, DIALOG_HISTORY, history);
      renderApp("/dialogs/2");
      await screen.findByText("dm 70");
      expect(requested).toEqual([newest(DIALOG_HISTORY)]);
      const socket = await socketReady();
      await settle();
      await loadOlder(1, "dm 1");
      expect(await shownIds()).toEqual(range(1, 70));

      history.add({ ...dm(71), text: "missed while offline" });
      const before_ = requested.length;
      readyAgain(socket);
      expect(
        await screen.findByText("missed while offline"),
      ).toBeInTheDocument();
      await waitFor(() => expect(requested.length - before_).toBe(2));
      await settle();
      expect(requested.slice(before_)).toEqual([
        newest(DIALOG_HISTORY),
        before(DIALOG_HISTORY, 22),
      ]);
      expect(await shownIds()).toEqual(range(1, 71));
    });
  },
);
