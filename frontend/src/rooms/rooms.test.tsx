// M03 UI tests: catalog, create, room view, Manage Room modal, invitations, realtime hints (2.4.x, 4.1.1, 4.5).
import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Ban, Invitation, Member, Room } from "../api/rooms";
import { ALICE, callInit, renderApp, stubApi, type Handler, type Reply } from "../test/fakeApi";
import { FakeWebSocket } from "../test/fakeWebSocket";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  FakeWebSocket.reset();
});

const BOB = { id: 2, username: "bob" };
const DAVE = { id: 4, username: "dave" };

function room(overrides: Partial<Room> = {}): Room {
  return {
    id: 10,
    name: "engineering",
    description: "backend + frontend",
    visibility: "public",
    owner: { id: ALICE.id, username: ALICE.username },
    member_count: 3,
    created_at: "2026-12-10T10:00:00Z",
    my_role: "owner",
    ...overrides,
  };
}

const MEMBERS: Member[] = [
  { id: ALICE.id, username: "alice", role: "owner", joined_at: "2026-12-10T10:00:00Z" },
  { id: DAVE.id, username: "dave", role: "admin", joined_at: "2026-12-10T10:01:00Z" },
  { id: BOB.id, username: "bob", role: "member", joined_at: "2026-12-10T10:02:00Z" },
];

type Routes = Record<string, Handler | Reply>;

function api(extra: Routes = {}, rooms: Room[] = [], invitations: Invitation[] = []) {
  return stubApi({
    "GET /api/auth/me": { status: 200, body: ALICE },
    "GET /api/rooms/mine": { status: 200, body: rooms },
    "GET /api/invitations": { status: 200, body: invitations },
    ...extra,
  });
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

function roomRoutes(r: Room, members: Member[] = MEMBERS): Routes {
  return {
    [`GET /api/rooms/${r.id}`]: { status: 200, body: r },
    [`GET /api/rooms/${r.id}/members`]: { status: 200, body: members },
    [`GET /api/rooms/${r.id}/messages?limit=50`]: { status: 200, body: { items: [], has_more: false } },
  };
}

describe("public room catalog (2.4.3)", () => {
  it("lists rooms with description and member count, searches, and joins", async () => {
    const lobby = room({ id: 11, name: "lobby", description: "say hi", member_count: 7, my_role: null });
    const fetchMock = api({
      "GET /api/rooms?limit=50&offset=0": { status: 200, body: { items: [lobby], total: 1 } },
      "GET /api/rooms?limit=50&offset=0&q=hi": { status: 200, body: { items: [lobby], total: 1 } },
      "POST /api/rooms/11/join": { status: 200, body: { ...lobby, my_role: "member" } },
      ...roomRoutes({ ...lobby, my_role: "member" }),
    });
    renderApp("/rooms");
    const table = await screen.findByRole("table", { name: "Public rooms" });
    const row = within(table).getByRole("row", { name: /lobby/ });
    expect(row).toHaveTextContent("say hi");
    expect(row).toHaveTextContent("7");

    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Search rooms"), "hi");
    await user.click(screen.getByRole("button", { name: "Search" }));
    await waitFor(() => expect(callInit(fetchMock, "GET /api/rooms?limit=50&offset=0&q=hi")).toBeDefined());

    await user.click(screen.getByRole("button", { name: "Join lobby" }));
    expect(await screen.findByRole("heading", { name: "# lobby" })).toBeInTheDocument();
    expect(callInit(fetchMock, "POST /api/rooms/11/join")?.headers).toMatchObject({ "X-CSRF-Protection": "1" });
  });

  it("shows the server's reason when joining fails (banned)", async () => {
    const lobby = room({ id: 11, name: "lobby", my_role: null });
    api({
      "GET /api/rooms?limit=50&offset=0": { status: 200, body: { items: [lobby], total: 1 } },
      "POST /api/rooms/11/join": { status: 403, body: { detail: "banned_from_room" } },
    });
    renderApp("/rooms");
    await userEvent.setup().click(await screen.findByRole("button", { name: "Join lobby" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("You are banned from this room.");
  });
});

describe("create room (2.4.1, 2.4.2)", () => {
  it("creates a private room and opens it", async () => {
    const created = room({ id: 12, name: "core-team", visibility: "private", member_count: 1, description: "" });
    const fetchMock = api({
      "POST /api/rooms": { status: 201, body: created },
      ...roomRoutes(created, [MEMBERS[0] as Member]),
    });
    renderApp("/");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Create room" }));
    const dialog = await screen.findByRole("dialog", { name: "Create room" });
    await user.type(within(dialog).getByLabelText(/^Room name/), "  core-team ");
    await user.click(within(dialog).getByLabelText("Private"));
    await user.click(within(dialog).getByRole("button", { name: "Create" }));
    expect(await screen.findByRole("heading", { name: "# core-team" })).toBeInTheDocument();
    const body: unknown = JSON.parse(String(callInit(fetchMock, "POST /api/rooms")?.body));
    expect(body).toEqual({ name: "core-team", description: "", visibility: "private" });
  });

  it("checks the name length before sending and shows a taken name", async () => {
    const fetchMock = api({ "POST /api/rooms": { status: 409, body: { detail: "room_name_taken" } } });
    renderApp("/");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Create room" }));
    const dialog = await screen.findByRole("dialog", { name: "Create room" });
    await user.type(within(dialog).getByLabelText(/^Room name/), "ab");
    await user.click(within(dialog).getByRole("button", { name: "Create" }));
    expect(within(dialog).getByRole("alert")).toHaveTextContent("3 to 64 characters");
    expect(callInit(fetchMock, "POST /api/rooms")).toBeUndefined();
    await user.type(within(dialog).getByLabelText(/^Room name/), "c");
    await user.click(within(dialog).getByRole("button", { name: "Create" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("A room with this name already exists.");
  });
});

describe("room view (2.4.5, 4.1.1)", () => {
  it("shows members with roles and presence, and the compacted room list on the right", async () => {
    const r = room();
    api(roomRoutes(r), [r]);
    renderApp("/rooms/10");
    expect(await screen.findByRole("heading", { name: "# engineering" })).toBeInTheDocument();
    await socketReady([{ user_id: DAVE.id, status: "afk" }]);
    const members = await screen.findByRole("list", { name: "Members (3)" });
    expect(within(members).getByText("dave").closest("li")).toHaveTextContent("AFK");
    expect(within(members).getByText("bob").closest("li")).toHaveTextContent("Offline");
    expect(within(members).getByText("alice").closest("li")).toHaveTextContent("(owner)");
    // Inside a room the room list is collapsed, accordion style.
    expect(screen.getByRole("button", { name: "Rooms" })).toHaveAttribute("aria-expanded", "false");
  });

  it("owner sees Manage room but no Leave; a plain member sees Leave but no Manage room", async () => {
    const r = room();
    api(roomRoutes(r), [r]);
    renderApp("/rooms/10");
    await screen.findByRole("heading", { name: "# engineering" });
    expect(screen.getByRole("button", { name: "Manage room" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Leave room" })).not.toBeInTheDocument();
    cleanup();

    const asMember = room({ my_role: "member", owner: BOB });
    api(roomRoutes(asMember), [asMember]);
    renderApp("/rooms/10");
    await screen.findByRole("heading", { name: "# engineering" });
    expect(screen.queryByRole("button", { name: "Manage room" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Leave room" })).toBeInTheDocument();
  });

  it("leaves after confirmation", async () => {
    const r = room({ my_role: "member", owner: BOB });
    const fetchMock = api({ ...roomRoutes(r), "POST /api/rooms/10/leave": { status: 204 } }, [r]);
    renderApp("/rooms/10");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Leave room" }));
    const dialog = await screen.findByRole("dialog", { name: "Leave # engineering?" });
    await user.click(within(dialog).getByRole("button", { name: "Leave" }));
    expect(await screen.findByRole("heading", { name: "Welcome, alice" })).toBeInTheDocument();
    expect(callInit(fetchMock, "POST /api/rooms/10/leave")).toBeDefined();
  });

  it("a non-member of a public room can join from the room page", async () => {
    let r = room({ my_role: null, owner: BOB });
    api({
      "GET /api/rooms/10": () => ({ status: 200, body: r }),
      "GET /api/rooms/10/members": { status: 200, body: MEMBERS },
      "POST /api/rooms/10/join": () => {
        r = { ...r, my_role: "member" };
        return { status: 200, body: r };
      },
    });
    renderApp("/rooms/10");
    await userEvent.setup().click(await screen.findByRole("button", { name: "Join room" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Join room" })).not.toBeInTheDocument());
  });

  it("a room the user cannot see shows a not-found message", async () => {
    api({ "GET /api/rooms/99": { status: 404, body: { detail: "room_not_found" } } });
    renderApp("/rooms/99");
    expect(await screen.findByRole("alert")).toHaveTextContent("does not exist or you have no access");
  });

  it("leaves the room view when the server says the user was banned (2.4.8)", async () => {
    const r = room({ my_role: "member", owner: BOB });
    api(roomRoutes(r), [r]);
    renderApp("/rooms/10");
    await screen.findByRole("heading", { name: "# engineering" });
    const socket = await socketReady();
    act(() => socket.serverSend({ type: "room_removed", room_id: 10, reason: "banned" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("You were removed from this room");
    expect(screen.queryByRole("heading", { name: "# engineering" })).not.toBeInTheDocument();
  });

  it("drops the removed notice when the user is back in the room, e.g. rejoined in another tab (M09)", async () => {
    let r = room({ my_role: "member", owner: BOB });
    api({ ...roomRoutes(r), "GET /api/rooms/10": () => ({ status: 200, body: r }) }, [r]);
    renderApp("/rooms/10");
    await screen.findByRole("heading", { name: "# engineering" });
    const socket = await socketReady();
    act(() => socket.serverSend({ type: "room_removed", room_id: 10, reason: "banned" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("You were removed from this room");
    // Unbanned and rejoined elsewhere: the server says the room changed, and the user is a member again.
    r = room({ my_role: "member", owner: BOB });
    act(() => socket.serverSend({ type: "room_changed", room_id: 10 }));
    expect(await screen.findByRole("heading", { name: "# engineering" })).toBeInTheDocument();
  });

  it("an older room load answering after the removal does not clear the notice (M09)", async () => {
    const r = room({ my_role: "member", owner: BOB });
    let calls = 0;
    let answer: (reply: Response) => void = () => {};
    const fetchMock = api(roomRoutes(r), [r]);
    const base = fetchMock.getMockImplementation();
    fetchMock.mockImplementation((input, init) => {
      if (String(input) === "/api/rooms/10" && ++calls === 2) {
        // The reload after `ready`: it answers only after the removal, with the membership as it was.
        return new Promise<Response>((resolve) => {
          answer = resolve;
        });
      }
      return base ? base(input, init) : Promise.reject(new Error("no fetch"));
    });
    renderApp("/rooms/10");
    await screen.findByRole("heading", { name: "# engineering" });
    const socket = await socketReady();
    await waitFor(() => expect(calls).toBe(2));
    act(() => socket.serverSend({ type: "room_removed", room_id: 10, reason: "banned" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("You were removed from this room");
    await act(async () => answer(new Response(JSON.stringify(r), { status: 200 })));
    expect(screen.getByRole("alert")).toHaveTextContent("You were removed from this room");
    expect(screen.queryByRole("heading", { name: "# engineering" })).not.toBeInTheDocument();
  });

  it("refetches the members when the server says the room changed", async () => {
    const r = room();
    let members = MEMBERS;
    api({ "GET /api/rooms/10": { status: 200, body: r }, "GET /api/rooms/10/members": () => ({ status: 200, body: members }) }, [r]);
    renderApp("/rooms/10");
    await screen.findByRole("list", { name: "Members (3)" });
    const socket = await socketReady();
    members = MEMBERS.slice(0, 2);
    act(() => socket.serverSend({ type: "room_changed", room_id: 10 }));
    expect(await screen.findByRole("list", { name: "Members (2)" })).toBeInTheDocument();
  });
});

async function openManage(r: Room, extra: Routes = {}) {
  const fetchMock = api({ ...roomRoutes(r), ...extra }, [r]);
  renderApp("/rooms/10");
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Manage room" }));
  const dialog = await screen.findByRole("dialog", { name: /Manage room/ });
  return { fetchMock, user, dialog };
}

describe("Manage Room modal (2.4.7, 4.5)", () => {
  it("owner: members tab offers the actions the wireframe shows", async () => {
    const { dialog } = await openManage(room());
    const table = within(dialog).getByRole("table", { name: "Members" });
    const alice = within(table).getByRole("row", { name: /alice/ });
    expect(within(alice).queryAllByRole("button")).toHaveLength(0);
    const dave = within(table).getByRole("row", { name: /dave/ });
    expect(within(dave).getByRole("button", { name: "Remove admin status from dave" })).toBeInTheDocument();
    expect(within(dave).getByRole("button", { name: "Ban dave" })).toBeInTheDocument();
    const bob = within(table).getByRole("row", { name: /bob/ });
    for (const name of ["Make admin (bob)", "Ban bob", "Remove from room (bob)"]) {
      expect(within(bob).getByRole("button", { name })).toBeInTheDocument();
    }
    expect(within(dialog).getByRole("tab", { name: "Settings" })).toBeInTheDocument();
  });

  it("admin (not owner): cannot ban another admin and has no Settings tab", async () => {
    const asDave = room({ my_role: "admin" });
    const members: Member[] = [...MEMBERS, { id: 5, username: "erin", role: "admin", joined_at: "2026-12-10T10:03:00Z" }];
    const fetchMock = api(roomRoutes(asDave, members), [asDave]);
    renderApp("/rooms/10");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Manage room" }));
    const dialog = await screen.findByRole("dialog", { name: /Manage room/ });
    const erin = within(within(dialog).getByRole("table", { name: "Members" })).getByRole("row", { name: /erin/ });
    expect(within(erin).queryByRole("button", { name: "Ban erin" })).not.toBeInTheDocument();
    expect(within(erin).getByRole("button", { name: "Remove admin status from erin" })).toBeInTheDocument();
    expect(within(dialog).queryByRole("tab", { name: "Settings" })).not.toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalled();
  });

  it("bans a member after confirmation", async () => {
    const { fetchMock, user, dialog } = await openManage(room(), { "POST /api/rooms/10/bans": { status: 204 } });
    await user.click(within(dialog).getByRole("button", { name: "Ban bob" }));
    const confirm = await screen.findByRole("dialog", { name: "Ban bob?" });
    await user.click(within(confirm).getByRole("button", { name: "Ban" }));
    await waitFor(() => expect(callInit(fetchMock, "POST /api/rooms/10/bans")).toBeDefined());
    expect(JSON.parse(String(callInit(fetchMock, "POST /api/rooms/10/bans")?.body))).toEqual({ user_id: BOB.id });
  });

  it("makes a member admin", async () => {
    const { fetchMock, user, dialog } = await openManage(room(), { "PUT /api/rooms/10/admins/2": { status: 204 } });
    await user.click(within(dialog).getByRole("button", { name: "Make admin (bob)" }));
    await waitFor(() => expect(callInit(fetchMock, "PUT /api/rooms/10/admins/2")).toBeDefined());
  });

  it("banned users tab shows who banned whom and when, and unbans", async () => {
    const bans: Ban[] = [{ user: { id: 7, username: "mike" }, banned_by: { id: 1, username: "alice" }, created_at: "2026-04-18T13:25:00Z" }];
    const { fetchMock, user, dialog } = await openManage(room(), {
      "GET /api/rooms/10/bans": { status: 200, body: bans },
      "DELETE /api/rooms/10/bans/7": { status: 204 },
    });
    await user.click(within(dialog).getByRole("tab", { name: "Banned users" }));
    const table = await within(dialog).findByRole("table", { name: "Banned users" });
    const row = within(table).getByRole("row", { name: /mike/ });
    expect(row).toHaveTextContent("alice");
    await user.click(within(row).getByRole("button", { name: "Unban mike" }));
    await waitFor(() => expect(callInit(fetchMock, "DELETE /api/rooms/10/bans/7")).toBeDefined());
  });

  it("settings tab saves changes and deletes the room after confirmation", async () => {
    const { fetchMock, user, dialog } = await openManage(room(), {
      "PATCH /api/rooms/10": { status: 200, body: room({ name: "eng" }) },
      "DELETE /api/rooms/10": { status: 204 },
    });
    await user.click(within(dialog).getByRole("tab", { name: "Settings" }));
    const name = within(dialog).getByLabelText(/^Room name/);
    await user.clear(name);
    await user.type(name, "eng");
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));
    expect(await within(dialog).findByText("Changes saved.")).toBeInTheDocument();
    expect(JSON.parse(String(callInit(fetchMock, "PATCH /api/rooms/10")?.body))).toMatchObject({ name: "eng" });

    await user.click(within(dialog).getByRole("button", { name: "Delete room" }));
    const confirm = await screen.findByRole("dialog", { name: "Delete # engineering?" });
    await user.click(within(confirm).getByRole("button", { name: "Delete room" }));
    expect(await screen.findByRole("heading", { name: "Welcome, alice" })).toBeInTheDocument();
    expect(callInit(fetchMock, "DELETE /api/rooms/10")).toBeDefined();
  });
});

describe("private rooms and invitations (2.4.4, 2.4.9)", () => {
  it("a member invites by username", async () => {
    const r = room({ visibility: "private", my_role: "member", owner: BOB });
    const fetchMock = api({ ...roomRoutes(r), "POST /api/rooms/10/invitations": { status: 204 } }, [r]);
    renderApp("/rooms/10");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Invite user" }));
    await user.type(screen.getByLabelText("Invite by username"), "carol");
    await user.click(screen.getByRole("button", { name: "Send invite" }));
    expect(await screen.findByText("Invitation sent to carol.")).toBeInTheDocument();
    expect(JSON.parse(String(callInit(fetchMock, "POST /api/rooms/10/invitations")?.body))).toEqual({ username: "carol" });
  });

  it("lists invitations; accept joins the room, decline removes it", async () => {
    const invitations: Invitation[] = [
      { room: { id: 10, name: "core-team", description: "" }, invited_by: BOB, created_at: "2026-12-10T10:00:00Z" },
      { room: { id: 20, name: "ops", description: "" }, invited_by: DAVE, created_at: "2026-12-10T09:00:00Z" },
    ];
    const joined = room({ name: "core-team", visibility: "private", my_role: "member", owner: BOB });
    const fetchMock = api(
      {
        "DELETE /api/invitations/20": { status: 204 },
        "POST /api/rooms/10/join": { status: 200, body: joined },
        ...roomRoutes(joined),
      },
      [],
      invitations,
    );
    renderApp("/rooms/private");
    const list = await screen.findByRole("list", { name: "Invitations" });
    expect(await within(list).findByText("# core-team")).toBeInTheDocument();
    expect(within(list).getByText(/Invited by bob/)).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(within(list).getByRole("button", { name: "Decline invitation to ops" }));
    await waitFor(() => expect(callInit(fetchMock, "DELETE /api/invitations/20")).toBeDefined());
    await user.click(within(list).getByRole("button", { name: "Accept invitation to core-team" }));
    expect(await screen.findByRole("heading", { name: "# core-team" })).toBeInTheDocument();
  });

  it("the sidebar shows pending invitations and refetches on invitations_changed", async () => {
    let invitations: Invitation[] = [];
    api({ "GET /api/invitations": () => ({ status: 200, body: invitations }) });
    renderApp("/");
    await screen.findByRole("heading", { name: "Welcome, alice" });
    const socket = await socketReady();
    expect(screen.queryByRole("link", { name: /Invitations/ })).not.toBeInTheDocument();
    invitations = [{ room: { id: 10, name: "core-team", description: "" }, invited_by: BOB, created_at: "2026-12-10T10:00:00Z" }];
    act(() => socket.serverSend({ type: "invitations_changed" }));
    expect(await screen.findByRole("link", { name: "Invitations: 1 pending" })).toBeInTheDocument();
  });

  it("the sidebar groups the user's rooms into public and private", async () => {
    api({}, [room(), room({ id: 12, name: "core-team", visibility: "private" })]);
    renderApp("/");
    const publicGroup = await screen.findByRole("region", { name: "Public rooms" });
    expect(await within(publicGroup).findByRole("link", { name: "# engineering" })).toHaveAttribute("href", "/rooms/10");
    const privateGroup = screen.getByRole("region", { name: "Private rooms" });
    expect(within(privateGroup).getByRole("link", { name: "# core-team" })).toBeInTheDocument();
  });
});
