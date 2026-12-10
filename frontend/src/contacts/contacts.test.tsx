// M05 UI tests: contacts page, friend requests (by username and from a room's member list), bans, the
// contacts sidebar with presence, and personal dialogs on the shared chat view (2.3.1-2.3.6, 2.5.1).
import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Dialog, Friend, FriendRequests } from "../api/contacts";
import type { Message } from "../api/messages";
import type { Member, Room } from "../api/rooms";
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
const DIALOG_NEWEST = "GET /api/dialogs/2/messages?limit=50";

type Routes = Record<string, Handler | Reply>;

function api(
  opts: { friends?: Friend[]; requests?: FriendRequests; dialogs?: Dialog[]; bans?: unknown[] } = {},
  extra: Routes = {},
) {
  return stubApi({
    "GET /api/auth/me": { status: 200, body: ALICE },
    "GET /api/rooms/mine": { status: 200, body: [] },
    "GET /api/invitations": { status: 200, body: [] },
    "GET /api/friends": { status: 200, body: opts.friends ?? [] },
    "GET /api/friend-requests": { status: 200, body: opts.requests ?? { incoming: [], outgoing: [] } },
    "GET /api/user-bans": { status: 200, body: opts.bans ?? [] },
    "GET /api/dialogs": { status: 200, body: opts.dialogs ?? [] },
    ...extra,
  });
}

const friend = (user: { id: number; username: string }): Friend => ({ user, since: "2026-12-10T10:00:00Z" });

function dm(id: number, overrides: Partial<Message> = {}): Message {
  return {
    id,
    room_id: null,
    author: BOB,
    text: `dm ${id}`,
    created_at: "2026-12-10T10:21:00Z",
    edited_at: null,
    reply_to: null,
    attachment: null,
    ...overrides,
  };
}

async function socketReady(presence: { user_id: number; status: "online" | "afk" }[] = []) {
  await waitFor(() => expect(FakeWebSocket.instances.length).toBeGreaterThan(0));
  const socket = FakeWebSocket.latest();
  act(() => {
    socket.serverOpen();
    socket.serverSend({ type: "ready", user_id: ALICE.id, presence: [{ user_id: ALICE.id, status: "online" }, ...presence] });
  });
  return socket;
}

describe("contacts page (2.3.1-2.3.5)", () => {
  it("sends a friend request by username with optional text", async () => {
    const fetchMock = api({}, { "POST /api/friend-requests": { status: 201, body: { status: "pending" } } });
    renderApp("/contacts");
    const user = userEvent.setup();
    await user.type(await screen.findByRole("textbox", { name: "Username" }), "bob");
    await user.type(screen.getByRole("textbox", { name: "Message (optional)" }), "hi, it's Alice");
    await user.click(screen.getByRole("button", { name: "Send friend request" }));
    expect(await screen.findByText("Friend request sent to bob.")).toBeInTheDocument();
    expect(JSON.parse(String(callInit(fetchMock, "POST /api/friend-requests")?.body))).toEqual({
      username: "bob",
      text: "hi, it's Alice",
    });
  });

  it("shows the server's reason when a request is refused", async () => {
    api({}, { "POST /api/friend-requests": { status: 403, body: { detail: "blocked" } } });
    renderApp("/contacts");
    const user = userEvent.setup();
    await user.type(await screen.findByRole("textbox", { name: "Username" }), "bob");
    await user.click(screen.getByRole("button", { name: "Send friend request" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("You cannot contact this user.");
  });

  it("lists incoming requests with their text and accepts one (2.3.3)", async () => {
    const fetchMock = api(
      { requests: { incoming: [{ user: BOB, text: "remember me?", created_at: "2026-12-10T10:00:00Z" }], outgoing: [] } },
      { "POST /api/friend-requests/2/accept": { status: 204 } },
    );
    renderApp("/contacts");
    expect(await screen.findByText("remember me?")).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Accept friend request from bob" }));
    await waitFor(() => expect(callInit(fetchMock, "POST /api/friend-requests/2/accept")).toBeDefined());
  });

  it("lists friends with presence; remove and ban go through a confirmation (2.3.4, 2.3.5)", async () => {
    const fetchMock = api(
      { friends: [friend(BOB), friend(CAROL)] },
      { "DELETE /api/friends/3": { status: 204 }, "POST /api/user-bans": { status: 204 } },
    );
    renderApp("/contacts");
    await socketReady([{ user_id: BOB.id, status: "afk" }]);
    const list = await screen.findByRole("list", { name: "Friends (2)" });
    const bobRow = within(list).getByText("bob").closest("li") as HTMLElement;
    expect(within(bobRow).getByText("AFK")).toBeInTheDocument();
    const carolRow = within(list).getByText("carol").closest("li") as HTMLElement;
    expect(within(carolRow).getByText("Offline")).toBeInTheDocument();
    expect(within(bobRow).getByRole("link", { name: "Message bob" })).toHaveAttribute("href", "/dialogs/2");

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Remove carol from friends" }));
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(callInit(fetchMock, "DELETE /api/friends/3")).toBeDefined());
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: "Ban bob" }));
    await user.click(within(await screen.findByRole("dialog", { name: "Ban bob?" })).getByRole("button", { name: "Ban" }));
    await waitFor(() => expect(callInit(fetchMock, "POST /api/user-bans")).toBeDefined());
    expect(JSON.parse(String(callInit(fetchMock, "POST /api/user-bans")?.body))).toEqual({ user_id: 2 });
  });

  it("refetches contacts on a contacts_changed hint", async () => {
    let friends: Friend[] = [];
    api({}, { "GET /api/friends": () => ({ status: 200, body: friends }) });
    renderApp("/contacts");
    const socket = await socketReady();
    await screen.findByText(/No friends yet\. Send a request/);
    friends = [friend(BOB)];
    act(() => socket.serverSend({ type: "contacts_changed" }));
    expect(await screen.findByRole("link", { name: "Message bob" })).toBeInTheDocument();
  });
});

describe("sidebar (4.1.1, 2.2.1)", () => {
  it("shows friends with presence, other dialogs, and a pending request count", async () => {
    api({
      friends: [friend(BOB)],
      dialogs: [{ peer: CAROL, state: "blocked", last_message_id: 9 }],
      requests: { incoming: [{ user: { id: 4, username: "dave" }, text: "", created_at: "2026-12-10T10:00:00Z" }], outgoing: [] },
    });
    renderApp("/");
    await socketReady([{ user_id: BOB.id, status: "online" }]);
    const friends = await screen.findByRole("list", { name: "Friends" });
    const bob = within(friends).getByRole("link", { name: /bob/ });
    expect(bob).toHaveAttribute("href", "/dialogs/2");
    expect(within(bob).getByText("Online")).toBeInTheDocument();
    const others = screen.getByRole("list", { name: "Other dialogs" });
    expect(within(others).getByRole("link", { name: /carol/ })).toHaveTextContent("blocked");
    expect(screen.getByRole("link", { name: "Friend requests: 1 pending" })).toBeInTheDocument();
  });
});

describe("room member list (2.3.2)", () => {
  const room: Room = {
    id: 10,
    name: "engineering",
    description: "",
    visibility: "public",
    owner: BOB,
    member_count: 3,
    created_at: "2026-12-10T10:00:00Z",
    my_role: "member",
  };
  const members: Member[] = [
    { id: BOB.id, username: "bob", role: "owner", joined_at: "2026-12-10T10:00:00Z" },
    { id: ALICE.id, username: "alice", role: "member", joined_at: "2026-12-10T10:01:00Z" },
    { id: CAROL.id, username: "carol", role: "member", joined_at: "2026-12-10T10:02:00Z" },
  ];

  it("offers Add friend for members who are not friends yet, and sends the request", async () => {
    const fetchMock = api(
      { friends: [friend(BOB)] },
      {
        "GET /api/rooms/10": { status: 200, body: room },
        "GET /api/rooms/10/members": { status: 200, body: members },
        "GET /api/rooms/10/messages?limit=50": { status: 200, body: { items: [], has_more: false } },
        "POST /api/friend-requests": { status: 201, body: { status: "pending" } },
      },
    );
    renderApp("/rooms/10");
    const add = await screen.findByRole("button", { name: "Add carol as a friend" });
    expect(screen.queryByRole("button", { name: "Add bob as a friend" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add alice as a friend" })).not.toBeInTheDocument();
    await userEvent.setup().click(add);
    expect(await screen.findByText("Friend request sent to carol.")).toBeInTheDocument();
    expect(JSON.parse(String(callInit(fetchMock, "POST /api/friend-requests")?.body))).toEqual({ username: "carol", text: "" });
  });
});

describe("personal dialog (2.5.1, 2.3.5, 2.3.6)", () => {
  function dialogApi(state: Dialog["state"], messages: Message[], extra: Routes = {}) {
    return api(
      { friends: state === "active" ? [friend(BOB)] : [] },
      {
        "GET /api/dialogs/2": { status: 200, body: { peer: BOB, state, last_message_id: messages.at(-1)?.id ?? null } },
        [DIALOG_NEWEST]: { status: 200, body: { items: messages, has_more: false } },
        ...extra,
      },
    );
  }

  it("shows the history and sends a message to the dialog endpoint", async () => {
    const fetchMock = dialogApi("active", [dm(1, { text: "hey alice" })], {
      "POST /api/dialogs/2/messages": (init) => {
        const sent = JSON.parse(String(init?.body)) as { text: string };
        return { status: 201, body: dm(5, { author: ME, text: sent.text }) };
      },
    });
    renderApp("/dialogs/2");
    expect(await screen.findByRole("heading", { name: "bob", level: 1 })).toBeInTheDocument();
    expect(await screen.findByText("hey alice")).toBeInTheDocument();
    const user = userEvent.setup();
    await user.type(screen.getByRole("textbox", { name: "Message" }), "hi bob{Enter}");
    await waitFor(() => expect(callInit(fetchMock, "POST /api/dialogs/2/messages")).toBeDefined());
    expect(await screen.findByText("hi bob")).toBeInTheDocument();
  });

  it("a frozen (blocked) dialog keeps its history visible but has no composer and no message actions", async () => {
    dialogApi("blocked", [dm(1, { text: "old words" }), dm(2, { author: ME, text: "my old words" })]);
    renderApp("/dialogs/2");
    expect(await screen.findByText("my old words")).toBeInTheDocument();
    expect(screen.getByText(/This conversation is frozen/)).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Message" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Actions for message/ })).not.toBeInTheDocument();
  });

  it("a former friend's dialog is read-only and offers Add friend", async () => {
    dialogApi("not_friends", [dm(1)]);
    renderApp("/dialogs/2");
    expect(await screen.findByText(/You are not friends/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add friend" })).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Message" })).not.toBeInTheDocument();
  });

  it("applies dialog frames for this peer only; room frames and other dialogs do not leak in", async () => {
    dialogApi("active", [dm(1, { text: "first" })]);
    renderApp("/dialogs/2");
    const socket = await socketReady();
    await screen.findByText("first");
    act(() => {
      socket.serverSend({ type: "message_created", message: dm(2, { text: "from bob live" }), peer_id: 2 });
      socket.serverSend({ type: "message_created", message: dm(3, { author: CAROL, text: "from carol" }), peer_id: 3 });
      socket.serverSend({ type: "message_created", message: { ...dm(4, { text: "room text" }), room_id: 10 } });
    });
    expect(await screen.findByText("from bob live")).toBeInTheDocument();
    expect(screen.queryByText("from carol")).not.toBeInTheDocument();
    expect(screen.queryByText("room text")).not.toBeInTheDocument();
    act(() => {
      socket.serverSend({ type: "message_updated", message: dm(2, { text: "edited live", edited_at: "2026-12-10T10:30:00Z" }), peer_id: 2 });
    });
    expect(await screen.findByText("edited live")).toBeInTheDocument();
    act(() => socket.serverSend({ type: "message_deleted", room_id: null, peer_id: 2, message_id: 1 }));
    await waitFor(() => expect(screen.queryByText("first")).not.toBeInTheDocument());
  });

  it("switches to read-only when a ban arrives as a contacts_changed hint", async () => {
    let state: Dialog["state"] = "active";
    dialogApi("active", [dm(1)], {
      "GET /api/dialogs/2": () => ({ status: 200, body: { peer: BOB, state, last_message_id: 1 } }),
    });
    renderApp("/dialogs/2");
    const socket = await socketReady();
    expect(await screen.findByRole("textbox", { name: "Message" })).toBeInTheDocument();
    state = "blocked";
    act(() => socket.serverSend({ type: "contacts_changed" }));
    expect(await screen.findByText(/This conversation is frozen/)).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Message" })).not.toBeInTheDocument();
  });

  it("an unknown user shows a not-found notice", async () => {
    api({}, { "GET /api/dialogs/99": { status: 404, body: { detail: "user_not_found" } } });
    renderApp("/dialogs/99");
    expect(await screen.findByText("This user does not exist.")).toBeInTheDocument();
  });
});
