// M07 UI tests: unread indicators near rooms and contacts, live counting, clearing on open, other tabs,
// hidden tabs, offline delivery through the counts endpoint (2.7.1, 4.4, 2.5.6).
import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Dialog, Friend } from "../api/contacts";
import type { Message } from "../api/messages";
import type { Room } from "../api/rooms";
import type { UnreadCounts } from "../api/unread";
import { ALICE, callInit, renderApp, stubApi, type Handler, type Reply } from "../test/fakeApi";
import { FakeWebSocket } from "../test/fakeWebSocket";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  FakeWebSocket.reset();
});

const ME = { id: ALICE.id, username: ALICE.username };
const BOB = { id: 2, username: "bob" };
const CAROL = { id: 3, username: "carol" };
const DAVE = { id: 4, username: "dave" };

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

const friend = (user: { id: number; username: string }): Friend => ({ user, since: "2026-12-10T10:00:00Z" });

type Routes = Record<string, Handler | Reply>;

function api(
  opts: { unread?: UnreadCounts | Handler; friends?: Friend[]; dialogs?: Dialog[]; messages?: Message[] } = {},
  extra: Routes = {},
) {
  const unread = opts.unread ?? { rooms: [], dialogs: [] };
  return stubApi({
    "GET /api/auth/me": { status: 200, body: ALICE },
    "GET /api/rooms/mine": { status: 200, body: [ROOM] },
    "GET /api/invitations": { status: 200, body: [] },
    "GET /api/friends": { status: 200, body: opts.friends ?? [friend(BOB)] },
    "GET /api/friend-requests": { status: 200, body: { incoming: [], outgoing: [] } },
    "GET /api/user-bans": { status: 200, body: [] },
    "GET /api/dialogs": { status: 200, body: opts.dialogs ?? [] },
    "GET /api/unread": typeof unread === "function" ? unread : { status: 200, body: unread },
    "GET /api/rooms/10": { status: 200, body: ROOM },
    "GET /api/rooms/10/members": { status: 200, body: [] },
    "GET /api/rooms/10/messages?limit=50": { status: 200, body: { items: opts.messages ?? [], has_more: false } },
    ...extra,
  });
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

function roomLink() {
  return screen.getByRole("link", { name: /^# engineering/ });
}

/** The link's name also carries the presence label first ("Offline bob ..."). */
function contactLink(name: string) {
  return within(screen.getByRole("list", { name: "Friends" })).getByRole("link", { name: new RegExp(`\\b${name}\\b`) });
}

/** The rooms accordion header; inside a room the list itself is collapsed (4.1.1). */
function roomsHeader() {
  return screen.getByRole("button", { name: /^Rooms/ });
}

function calls(fetchMock: ReturnType<typeof stubApi>, key: string): number {
  return fetchMock.mock.calls.filter(([input, init]) => `${init?.method ?? "GET"} ${String(input)}` === key).length;
}

describe("indicators (2.7.1, 4.4, 2.5.6)", () => {
  it("shows counts from the server next to rooms and contacts after connecting", async () => {
    api({ unread: { rooms: [{ room_id: 10, count: 3 }], dialogs: [{ peer_id: 2, count: 100 }] } });
    renderApp("/");
    await socketReady();
    await waitFor(() => expect(roomLink()).toHaveAccessibleName("# engineering 3 unread"));
    expect(contactLink("bob")).toHaveAccessibleName(/bob 99\+ unread$/);
    // The rooms header carries the total, so it is visible when the list is collapsed.
    expect(screen.getByRole("button", { name: /Rooms 3 unread/ })).toBeInTheDocument();
  });

  it("shows no indicator when nothing is unread", async () => {
    api();
    renderApp("/");
    await socketReady();
    await waitFor(() => expect(roomLink()).toHaveAccessibleName("# engineering"));
    expect(screen.queryByTestId("unread-badge")).not.toBeInTheDocument();
  });

  it("counts new messages from others in chats that are not open, not one's own", async () => {
    api();
    renderApp("/");
    const socket = await socketReady();
    await screen.findByRole("link", { name: /^# engineering/ });
    act(() => {
      socket.serverSend({ type: "message_created", message: msg(5), peer_id: null });
      socket.serverSend({ type: "message_created", message: msg(6), peer_id: null });
      socket.serverSend({ type: "message_created", message: msg(7, { author: ME }), peer_id: null });
      socket.serverSend({ type: "message_created", message: msg(8, { room_id: null }), peer_id: BOB.id });
    });
    expect(roomLink()).toHaveAccessibleName("# engineering 2 unread");
    expect(contactLink("bob")).toHaveAccessibleName(/bob 1 unread$/);
  });

  it("replaces the count when another tab read the chat", async () => {
    api({ unread: { rooms: [{ room_id: 10, count: 4 }], dialogs: [] } });
    renderApp("/");
    const socket = await socketReady();
    await waitFor(() => expect(roomLink()).toHaveAccessibleName("# engineering 4 unread"));
    act(() => socket.serverSend({ type: "unread", room_id: 10, peer_id: null, count: 0 }));
    expect(roomLink()).toHaveAccessibleName("# engineering");
  });

  it("refetches counts after a message is deleted in a chat with unread messages", async () => {
    // The server's answer depends on whether the message is gone, not on the call number: other refetches
    // (for example on `ready`) may land at any time and must not use up the "after delete" answer.
    let deleted = false;
    const fetchMock = api({
      unread: () => ({ status: 200, body: { rooms: [{ room_id: 10, count: deleted ? 1 : 2 }], dialogs: [] } }),
    });
    renderApp("/");
    const socket = await socketReady();
    await waitFor(() => expect(roomLink()).toHaveAccessibleName("# engineering 2 unread"));
    const before = calls(fetchMock, "GET /api/unread");
    deleted = true;
    act(() => socket.serverSend({ type: "message_deleted", room_id: 10, peer_id: null, message_id: 5 }));
    await waitFor(() => expect(roomLink()).toHaveAccessibleName("# engineering 1 unread"));
    expect(calls(fetchMock, "GET /api/unread")).toBeGreaterThan(before);
  });

  it("keeps the newest counts when an older load answers last", async () => {
    // Load 1 (ready) answers 2; load 2 (a second ready) is held with a stale 5; load 3 (after a deletion)
    // answers 1. Releasing load 2 afterwards must not bring back its older counts.
    let served = 0;
    let release: (reply: Reply) => void = () => undefined;
    const reply = (count: number): Reply => ({ status: 200, body: { rooms: [{ room_id: 10, count }], dialogs: [] } });
    api({
      unread: () => {
        served += 1;
        if (served === 1) return reply(2);
        if (served === 2) return new Promise<Reply>((resolve) => (release = resolve));
        return reply(1);
      },
    });
    renderApp("/");
    const socket = await socketReady();
    await waitFor(() => expect(roomLink()).toHaveAccessibleName("# engineering 2 unread"));
    act(() => socket.serverSend({ type: "ready", user_id: ALICE.id, presence: [{ user_id: ALICE.id, status: "online" }] }));
    await waitFor(() => expect(served).toBe(2));
    act(() => socket.serverSend({ type: "message_deleted", room_id: 10, peer_id: null, message_id: 5 }));
    await waitFor(() => expect(roomLink()).toHaveAccessibleName("# engineering 1 unread"));
    await act(async () => {
      release(reply(5));
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    expect(roomLink()).toHaveAccessibleName("# engineering 1 unread");
  });

  it("drops the room's count when the user loses the room", async () => {
    api({ unread: { rooms: [{ room_id: 10, count: 4 }], dialogs: [] } });
    renderApp("/");
    const socket = await socketReady();
    await waitFor(() => expect(roomLink()).toHaveAccessibleName("# engineering 4 unread"));
    act(() => socket.serverSend({ type: "room_removed", room_id: 10, reason: "banned" }));
    await waitFor(() => expect(screen.queryByTestId("unread-badge")).not.toBeInTheDocument());
  });
});

describe("clearing on open (2.7.1)", () => {
  it("marks the room read up to the newest message when it is opened, and again for new messages", async () => {
    const fetchMock = api(
      { unread: { rooms: [{ room_id: 10, count: 2 }], dialogs: [] }, messages: [msg(1), msg(2)] },
      { "POST /api/rooms/10/read": { status: 200, body: { count: 0 } } },
    );
    renderApp("/rooms/10");
    const socket = await socketReady();
    await waitFor(() => expect(callInit(fetchMock, "POST /api/rooms/10/read")).toBeDefined());
    expect(JSON.parse(String(callInit(fetchMock, "POST /api/rooms/10/read")?.body))).toEqual({ message_id: 2 });
    await waitFor(() => expect(roomsHeader()).toHaveAccessibleName("Rooms"));

    act(() => socket.serverSend({ type: "message_created", message: msg(3), peer_id: null }));
    await waitFor(() => expect(calls(fetchMock, "POST /api/rooms/10/read")).toBe(2));
    const last = fetchMock.mock.calls.filter(([input]) => String(input) === "/api/rooms/10/read").at(-1);
    expect(JSON.parse(String(last?.[1]?.body))).toEqual({ message_id: 3 });
    expect(roomsHeader()).toHaveAccessibleName("Rooms");
  });

  it("does not mark anything read while the tab is hidden; does so when it becomes visible", async () => {
    const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    const fetchMock = api(
      { messages: [msg(1)] },
      { "POST /api/rooms/10/read": { status: 200, body: { count: 0 } } },
    );
    renderApp("/rooms/10");
    const socket = await socketReady();
    await screen.findByText("message 1");
    act(() => socket.serverSend({ type: "message_created", message: msg(2), peer_id: null }));
    await screen.findByText("message 2");
    expect(roomsHeader()).toHaveAccessibleName("Rooms 1 unread");
    expect(calls(fetchMock, "POST /api/rooms/10/read")).toBe(0);

    visibility.mockReturnValue("visible");
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await waitFor(() => expect(calls(fetchMock, "POST /api/rooms/10/read")).toBe(1));
    expect(JSON.parse(String(callInit(fetchMock, "POST /api/rooms/10/read")?.body))).toEqual({ message_id: 2 });
    expect(roomsHeader()).toHaveAccessibleName("Rooms");
  });

  it("marks a personal dialog read when it is opened", async () => {
    const dm = msg(7, { room_id: null });
    const fetchMock = api(
      { unread: { rooms: [], dialogs: [{ peer_id: 2, count: 1 }] } },
      {
        "GET /api/dialogs/2": { status: 200, body: { peer: BOB, state: "active", last_message_id: 7 } },
        "GET /api/dialogs/2/messages?limit=50": { status: 200, body: { items: [dm], has_more: false } },
        "POST /api/dialogs/2/read": { status: 200, body: { count: 0 } },
      },
    );
    renderApp("/dialogs/2");
    await socketReady();
    await waitFor(() => expect(callInit(fetchMock, "POST /api/dialogs/2/read")).toBeDefined());
    expect(JSON.parse(String(callInit(fetchMock, "POST /api/dialogs/2/read")?.body))).toEqual({ message_id: 7 });
    await waitFor(() => expect(contactLink("bob")).toHaveAccessibleName(/bob$/));
  });
});

describe("dialog list order (follow-up from M05)", () => {
  it("moves a dialog up when a message arrives in it", async () => {
    api({
      friends: [],
      dialogs: [
        { peer: CAROL, state: "not_friends", last_message_id: 5 },
        { peer: DAVE, state: "not_friends", last_message_id: 4 },
      ],
    });
    renderApp("/");
    const socket = await socketReady();
    const list = await screen.findByRole("list", { name: "Other dialogs" });
    const order = () => within(list).getAllByRole("link").map((a) => a.getAttribute("href"));
    await waitFor(() => expect(order()).toEqual(["/dialogs/3", "/dialogs/4"]));
    act(() => socket.serverSend({ type: "message_created", message: msg(9, { room_id: null, author: DAVE }), peer_id: DAVE.id }));
    expect(order()).toEqual(["/dialogs/4", "/dialogs/3"]);
  });
});
