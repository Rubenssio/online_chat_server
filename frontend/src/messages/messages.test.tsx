// M04 UI tests: history, send, multiline, emoji, 3 KB limit, reply, edit, delete, live frames, infinite
// scroll and autoscroll (2.5.2-2.5.6, 4.2, 4.3, 4.5 delete messages).
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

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
const NEWEST = "GET /api/rooms/10/messages?limit=50";

function room(overrides: Partial<Room> = {}): Room {
  return {
    id: 10,
    name: "engineering",
    description: "",
    visibility: "public",
    owner: BOB,
    member_count: 2,
    created_at: "2026-12-10T10:00:00Z",
    my_role: "member",
    ...overrides,
  };
}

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

type Routes = Record<string, Handler | Reply>;

function api(messages: Message[], extra: Routes = {}, r: Room = room()) {
  return stubApi({
    "GET /api/auth/me": { status: 200, body: ALICE },
    "GET /api/rooms/mine": { status: 200, body: [r] },
    "GET /api/invitations": { status: 200, body: [] },
    "GET /api/rooms/10": { status: 200, body: r },
    "GET /api/rooms/10/members": { status: 200, body: MEMBERS },
    [NEWEST]: { status: 200, body: { items: messages, has_more: false } },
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

async function messageList() {
  return screen.findByRole("list", { name: "Messages" });
}

function item(text: string): HTMLElement {
  const li = screen.getByText(text).closest("li");
  if (!li) throw new Error(`no message item for ${text}`);
  return li;
}

function bodyOf(fetchMock: ReturnType<typeof stubApi>, key: string): unknown {
  return JSON.parse(String(callInit(fetchMock, key)?.body));
}

describe("history (2.5.6, 2.5.3, 2.5.4)", () => {
  it("shows messages oldest first with author, reply quote, edited indicator and deleted authors", async () => {
    api([
      msg(1, { text: "Hello team" }),
      msg(2, { author: ME, text: "line one\nline two", edited_at: "2026-12-10T10:30:00Z" }),
      msg(3, { author: null, text: "from a gone account", reply_to: { id: 1, author: BOB, text: "Hello team", attachment_name: null } }),
    ]);
    renderApp("/rooms/10");
    const list = await messageList();
    await within(list).findByText("from a gone account");
    const items = within(list).getAllByRole("listitem");
    expect(items.map((li) => li.getAttribute("data-message-id"))).toEqual(["1", "2", "3"]);
    expect(items[1]).toHaveTextContent("alice");
    expect(items[1]).toHaveTextContent("(edited)");
    expect(within(items[1] as HTMLElement).getByText(/line one/).textContent).toContain("line one\nline two");
    expect(items[0]).not.toHaveTextContent("(edited)");
    expect(items[2]).toHaveTextContent("deleted user");
    expect(items[2]).toHaveTextContent("replied to bob");
    expect(within(items[2] as HTMLElement).getByLabelText("Quoted message from bob")).toHaveTextContent("Hello team");
  });

  it("a non-member of a public room sees no messages and is not sent to the messages API", async () => {
    const fetchMock = api([msg(1)], {}, room({ my_role: null }));
    renderApp("/rooms/10");
    expect(await screen.findByText(/Join the room to read and send messages/)).toBeInTheDocument();
    expect(callInit(fetchMock, NEWEST)).toBeUndefined();
  });
});

describe("composing (2.5.2, 4.3)", () => {
  it("sends with Enter, adds a line with Shift+Enter, and shows the sent message", async () => {
    const fetchMock = api([], {
      "POST /api/rooms/10/messages": (init) => {
        const sent = JSON.parse(String(init?.body)) as { text: string };
        return { status: 201, body: msg(5, { author: ME, text: sent.text }) };
      },
    });
    renderApp("/rooms/10");
    await screen.findByText("No messages yet. Say hello!");
    const user = userEvent.setup();
    const input = screen.getByRole("textbox", { name: "Message" });
    await user.type(input, "first line{Shift>}{Enter}{/Shift}second line");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(callInit(fetchMock, "POST /api/rooms/10/messages")).toBeDefined());
    expect(bodyOf(fetchMock, "POST /api/rooms/10/messages")).toEqual({ text: "first line\nsecond line", reply_to_id: null });
    expect(callInit(fetchMock, "POST /api/rooms/10/messages")?.headers).toMatchObject({ "X-CSRF-Protection": "1" });
    const list = await messageList();
    expect(await within(list).findByText(/first line/)).toBeInTheDocument();
    expect(input).toHaveValue("");
  });

  it("does not send blank text", async () => {
    const fetchMock = api([]);
    renderApp("/rooms/10");
    const user = userEvent.setup();
    const input = await screen.findByRole("textbox", { name: "Message" });
    await user.type(input, "   {Enter}");
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    expect(callInit(fetchMock, "POST /api/rooms/10/messages")).toBeUndefined();
  });

  it("blocks text over 3 KB of UTF-8, counting bytes rather than characters", async () => {
    api([]);
    renderApp("/rooms/10");
    const user = userEvent.setup();
    const input = await screen.findByRole("textbox", { name: "Message" });
    await user.click(input);
    await user.paste("€".repeat(1024)); // 1024 characters, 3072 bytes: exactly the limit
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
    await user.paste("x");
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    expect(screen.getByText("Too long: 3073 of 3072 bytes.")).toBeInTheDocument();
  });

  it("inserts an emoji from the picker at the cursor", async () => {
    api([]);
    renderApp("/rooms/10");
    const user = userEvent.setup();
    const input = await screen.findByRole("textbox", { name: "Message" });
    await user.type(input, "great ");
    await user.click(screen.getByRole("button", { name: "Insert emoji" }));
    await user.click(within(await screen.findByRole("dialog", { name: "Emoji" })).getByRole("button", { name: "thumbs up" }));
    expect(input).toHaveValue("great 👍");
  });

  it("shows the server's error and keeps the text", async () => {
    api([], { "POST /api/rooms/10/messages": { status: 404, body: { detail: "reply_not_found" } } });
    renderApp("/rooms/10");
    const user = userEvent.setup();
    const input = await screen.findByRole("textbox", { name: "Message" });
    await user.type(input, "hello{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("The message you are replying to was deleted.");
    expect(input).toHaveValue("hello");
  });
});

describe("reply, edit, delete (2.5.3-2.5.5, 4.5)", () => {
  it("replies to a message: shows what is being replied to and sends its id", async () => {
    const fetchMock = api([msg(1, { text: "Hello team" })], {
      "POST /api/rooms/10/messages": {
        status: 201,
        body: msg(2, { author: ME, text: "hi!", reply_to: { id: 1, author: BOB, text: "Hello team", attachment_name: null } }),
      },
    });
    renderApp("/rooms/10");
    await screen.findByText("Hello team");
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /Actions for message from bob/ }));
    await user.click(await screen.findByRole("menuitem", { name: "Reply" }));
    expect(screen.getByText("Replying to bob: Hello team")).toBeInTheDocument();
    await user.keyboard("hi!{Enter}");
    await waitFor(() => expect(callInit(fetchMock, "POST /api/rooms/10/messages")).toBeDefined());
    expect(bodyOf(fetchMock, "POST /api/rooms/10/messages")).toEqual({ text: "hi!", reply_to_id: 1 });
    await waitFor(() => expect(screen.queryByText("Replying to bob: Hello team")).not.toBeInTheDocument());
    expect(within(item("hi!")).getByLabelText("Quoted message from bob")).toHaveTextContent("Hello team");
  });

  it("edits own message and shows the edited indicator; others' messages have no Edit", async () => {
    const fetchMock = api([msg(1), msg(2, { author: ME, text: "teh typo" })], {
      "PATCH /api/rooms/10/messages/2": {
        status: 200,
        body: msg(2, { author: ME, text: "the typo", edited_at: "2026-12-10T10:40:00Z" }),
      },
    });
    renderApp("/rooms/10");
    await screen.findByText("teh typo");
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /Actions for message from bob/ }));
    expect(screen.queryByRole("menuitem", { name: "Edit" })).not.toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Delete" })).not.toBeInTheDocument();
    await user.keyboard("{Escape}");

    await user.click(screen.getByRole("button", { name: /Actions for message from alice/ }));
    await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
    const field = screen.getByRole("textbox", { name: "Edit message" });
    await user.clear(field);
    await user.type(field, "the typo{Enter}");
    await waitFor(() => expect(bodyOf(fetchMock, "PATCH /api/rooms/10/messages/2")).toEqual({ text: "the typo" }));
    expect(await screen.findByText("the typo")).toBeInTheDocument();
    expect(item("the typo")).toHaveTextContent("(edited)");
  });

  it("a room admin deletes another user's message through a confirmation dialog", async () => {
    const fetchMock = api([msg(1, { text: "spam" })], { "DELETE /api/rooms/10/messages/1": { status: 204 } }, room({ my_role: "admin" }));
    renderApp("/rooms/10");
    await screen.findByText("spam");
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /Actions for message from bob/ }));
    await user.click(await screen.findByRole("menuitem", { name: "Delete" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete message?" });
    expect(dialog).toHaveTextContent("Delete this message from bob?");
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(screen.queryByText("spam")).not.toBeInTheDocument());
    expect(callInit(fetchMock, "DELETE /api/rooms/10/messages/1")?.headers).toMatchObject({ "X-CSRF-Protection": "1" });
  });
});

describe("live updates (2.5.6, 3.2)", () => {
  it("applies created, updated and deleted frames for this room only, and announces new messages", async () => {
    api([msg(1, { text: "Hello team" })]);
    renderApp("/rooms/10");
    await screen.findByText("Hello team");
    const socket = await socketReady();

    act(() => {
      socket.serverSend({ type: "message_created", message: msg(3, { text: "third", reply_to: { id: 1, author: BOB, text: "Hello team", attachment_name: null } }) });
      socket.serverSend({ type: "message_created", message: msg(2, { text: "second" }) }); // out of order
      socket.serverSend({ type: "message_created", message: msg(9, { room_id: 99, text: "other room" }) });
    });
    const list = await messageList();
    const ids = within(list).getAllByRole("listitem").map((li) => li.getAttribute("data-message-id"));
    expect(ids).toEqual(["1", "2", "3"]);
    expect(screen.queryByText("other room")).not.toBeInTheDocument();
    expect(screen.getByRole("status", { name: "New messages" }).textContent ?? "").toBe("bob: second");

    act(() => socket.serverSend({ type: "message_updated", message: msg(1, { text: "Hello all", edited_at: "2026-12-10T11:00:00Z" }) }));
    expect(await screen.findAllByText("Hello all")).toHaveLength(2); // the message and its quote
    expect(within(item("third")).getByLabelText("Quoted message from bob")).toHaveTextContent("Hello all");

    // An edit of a message that is not loaded (older history) does not insert it out of place.
    act(() => socket.serverSend({ type: "message_updated", message: msg(0, { text: "old, edited" }) }));
    expect(screen.queryByText("old, edited")).not.toBeInTheDocument();

    act(() => socket.serverSend({ type: "message_deleted", room_id: 10, message_id: 1 }));
    await waitFor(() => expect(screen.queryByText("Hello all")).not.toBeInTheDocument());
    expect(within(item("third")).queryByLabelText(/Quoted message/)).not.toBeInTheDocument();
  });

  it("reloads the newest page after a reconnect", async () => {
    let calls = 0;
    api([], {
      [NEWEST]: () => {
        calls += 1;
        const items = calls === 1 ? [msg(1)] : [msg(1), msg(2, { text: "missed while offline" })];
        return { status: 200, body: { items, has_more: false } };
      },
    });
    renderApp("/rooms/10");
    await screen.findByText("message 1");
    await socketReady();
    expect(await screen.findByText("missed while offline")).toBeInTheDocument();
  });
});

describe("reload races (M09)", () => {
  it("a message deleted while the post-reconnect reload is in flight stays gone", async () => {
    let calls = 0;
    let answer: (reply: Response) => void = () => {};
    const fetchMock = api([msg(1), msg(2, { text: "doomed" })]);
    const base = fetchMock.getMockImplementation();
    fetchMock.mockImplementation((input, init) => {
      if (String(input) === "/api/rooms/10/messages?limit=50" && ++calls === 2) {
        // The reload after `ready`: answer later, with the page as it was before the deletion.
        return new Promise<Response>((resolve) => {
          answer = resolve;
        });
      }
      return base ? base(input, init) : Promise.reject(new Error("no fetch"));
    });
    renderApp("/rooms/10");
    await screen.findByText("doomed");
    const socket = await socketReady();
    await waitFor(() => expect(calls).toBe(2));
    act(() => socket.serverSend({ type: "message_deleted", room_id: 10, peer_id: null, message_id: 2 }));
    await waitFor(() => expect(screen.queryByText("doomed")).not.toBeInTheDocument());
    const stale = { items: [msg(1), msg(2, { text: "doomed" })], has_more: false };
    await act(async () => answer(new Response(JSON.stringify(stale), { status: 200 })));
    await screen.findByText("message 1");
    expect(screen.queryByText("doomed")).not.toBeInTheDocument();
  });
});

describe("infinite scroll and autoscroll (4.2)", () => {
  function fakeGeometry(el: HTMLElement, sizes: { scrollHeight: number; clientHeight: number }) {
    Object.defineProperty(el, "scrollHeight", { configurable: true, get: () => sizes.scrollHeight });
    Object.defineProperty(el, "clientHeight", { configurable: true, get: () => sizes.clientHeight });
  }

  it("loads older messages when scrolled to the top, and with the button", async () => {
    const page1 = Array.from({ length: 3 }, (_, i) => msg(101 + i));
    const fetchMock = api([], {
      [NEWEST]: { status: 200, body: { items: page1, has_more: true } },
      "GET /api/rooms/10/messages?limit=50&before=101": { status: 200, body: { items: [msg(51), msg(52)], has_more: true } },
      "GET /api/rooms/10/messages?limit=50&before=51": { status: 200, body: { items: [msg(1)], has_more: false } },
    });
    renderApp("/rooms/10");
    await screen.findByText("message 101");
    const region = screen.getByRole("region", { name: "Message history" });
    fakeGeometry(region, { scrollHeight: 2000, clientHeight: 400 });
    region.scrollTop = 0;
    fireEvent.scroll(region);
    expect(await screen.findByText("message 51")).toBeInTheDocument();
    expect(callInit(fetchMock, "GET /api/rooms/10/messages?limit=50&before=101")).toBeDefined();

    await userEvent.setup().click(screen.getByRole("button", { name: "Load older messages" }));
    expect(await screen.findByText("message 1")).toBeInTheDocument();
    expect(screen.getByText("Beginning of the room history")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Load older messages" })).not.toBeInTheDocument();
    const ids = within(await messageList()).getAllByRole("listitem").map((li) => li.getAttribute("data-message-id"));
    expect(ids).toEqual(["1", "51", "52", "101", "102", "103"]);
  });

  it("follows new messages at the bottom, but not after the reader scrolled up", async () => {
    api([msg(1)]);
    renderApp("/rooms/10");
    await screen.findByText("message 1");
    const socket = await socketReady();
    const region = screen.getByRole("region", { name: "Message history" });
    const sizes = { scrollHeight: 1000, clientHeight: 400 };
    fakeGeometry(region, sizes);

    // At the bottom: a new message scrolls into view.
    region.scrollTop = 600;
    fireEvent.scroll(region);
    sizes.scrollHeight = 1100;
    act(() => socket.serverSend({ type: "message_created", message: msg(2) }));
    await screen.findByText("message 2");
    expect(region.scrollTop).toBe(1100);

    // Scrolled up to read: no forced scroll, a way back down instead.
    region.scrollTop = 300;
    fireEvent.scroll(region);
    sizes.scrollHeight = 1200;
    act(() => socket.serverSend({ type: "message_created", message: msg(3) }));
    await screen.findByText("message 3");
    expect(region.scrollTop).toBe(300);
    await userEvent.setup().click(screen.getByRole("button", { name: "Jump to newest" }));
    expect(region.scrollTop).toBe(1200);
  });

  it("keeps the first visible message in place when a message above it is deleted (S02f)", async () => {
    api(Array.from({ length: 10 }, (_, i) => msg(i + 1)));
    renderApp("/rooms/10");
    await screen.findByText("message 10");
    const socket = await socketReady();
    const region = screen.getByRole("region", { name: "Message history" });
    // A fake layout: every message is 100 px tall, the region's top is at 0, and nothing else takes space.
    const rows = () => Array.from(region.querySelectorAll<HTMLElement>("li[data-message-id]"));
    const sizes = { scrollHeight: 1000, clientHeight: 400 };
    fakeGeometry(region, sizes);
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      const index = rows().indexOf(this);
      const top = index < 0 ? 0 : index * 100 - region.scrollTop;
      return { top, bottom: index < 0 ? 0 : top + 100, left: 0, right: 0, width: 0, height: 0, x: 0, y: top } as DOMRect;
    });

    region.scrollTop = 450; // message 5 is the first visible one, half of it above the edge
    fireEvent.scroll(region);
    sizes.scrollHeight = 900;
    act(() => socket.serverSend({ type: "message_deleted", room_id: 10, peer_id: null, message_id: 2 }));
    await waitFor(() => expect(screen.queryByText("message 2")).not.toBeInTheDocument());
    expect(region.scrollTop).toBe(350);
  });
});

describe("attachments (2.6.1-2.6.3, 4.3)", () => {
  const DOC = { id: 7, filename: "spec-v3.pdf", size: 2048, content_type: "application/octet-stream", is_image: false, comment: "latest requirements" };
  const PIC = { id: 8, filename: "cat.png", size: 100, content_type: "image/png", is_image: true, comment: "" };

  function formOf(fetchMock: ReturnType<typeof stubApi>, key: string): FormData {
    const body = callInit(fetchMock, key)?.body;
    if (!(body instanceof FormData)) throw new Error("not a multipart body");
    return body;
  }

  it("attaches a file with the Attach button, with a comment, and sends it without text", async () => {
    const fetchMock = api([], {
      "POST /api/rooms/10/attachments": { status: 201, body: msg(5, { author: ME, text: "", attachment: DOC }) },
    });
    renderApp("/rooms/10");
    await screen.findByText("No messages yet. Say hello!");
    const user = userEvent.setup();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    await user.upload(screen.getByLabelText("Choose a file to attach"), new File(["%PDF"], "spec-v3.pdf", { type: "application/pdf" }));
    expect(screen.getByLabelText("Attached file spec-v3.pdf")).toBeInTheDocument();
    await user.type(screen.getByRole("textbox", { name: "Comment on the file (optional)" }), "latest requirements");
    await user.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(callInit(fetchMock, "POST /api/rooms/10/attachments")).toBeDefined());
    const form = formOf(fetchMock, "POST /api/rooms/10/attachments");
    expect((form.get("file") as File).name).toBe("spec-v3.pdf");
    expect(form.get("comment")).toBe("latest requirements");
    expect(form.get("text")).toBeNull();
    expect(form.get("reply_to_id")).toBeNull();
    // Multipart: the browser sets Content-Type with the boundary; the CSRF header is still sent.
    expect(callInit(fetchMock, "POST /api/rooms/10/attachments")?.headers).toEqual({ "X-CSRF-Protection": "1" });
    const link = await within(await messageList()).findByRole("link", { name: /spec-v3\.pdf/ });
    expect(link).toHaveAttribute("href", "/api/attachments/7");
    expect(screen.queryByLabelText("Attached file spec-v3.pdf")).not.toBeInTheDocument();
  });

  it("a pasted image becomes the attachment, and text is sent with it", async () => {
    const fetchMock = api([], {
      "POST /api/rooms/10/attachments": { status: 201, body: msg(5, { author: ME, text: "look", attachment: PIC }) },
    });
    renderApp("/rooms/10");
    await screen.findByText("No messages yet. Say hello!");
    const input = screen.getByRole("textbox", { name: "Message" });
    const pasted = new File(["\x89PNG"], "image.png", { type: "image/png" });
    fireEvent.paste(input, { clipboardData: { files: [pasted], getData: () => "" } });
    expect(await screen.findByLabelText("Attached file image.png")).toBeInTheDocument();
    const user = userEvent.setup();
    await user.type(input, "look{Enter}");
    await waitFor(() => expect(callInit(fetchMock, "POST /api/rooms/10/attachments")).toBeDefined());
    const form = formOf(fetchMock, "POST /api/rooms/10/attachments");
    expect(form.get("text")).toBe("look");
    expect((form.get("file") as File).name).toBe("image.png");
    const image = await screen.findByRole("img", { name: "cat.png" });
    expect(image).toHaveAttribute("src", "/api/attachments/8");
  });

  it("says so when a paste holds several files, and attaches only the first (M09)", async () => {
    api([]);
    renderApp("/rooms/10");
    await screen.findByText("No messages yet. Say hello!");
    const input = screen.getByRole("textbox", { name: "Message" });
    const first = new File(["a"], "a.txt", { type: "text/plain" });
    const second = new File(["b"], "b.txt", { type: "text/plain" });
    fireEvent.paste(input, { clipboardData: { files: [first, second], getData: () => "" } });
    expect(await screen.findByLabelText("Attached file a.txt")).toBeInTheDocument();
    expect(screen.queryByLabelText("Attached file b.txt")).not.toBeInTheDocument();
    expect(screen.getByText("Only one file per message: attached a.txt.")).toHaveAttribute("role", "status");
  });

  it("warns about an image over 3 MB before sending, and can remove the file", async () => {
    api([]);
    renderApp("/rooms/10");
    await screen.findByText("No messages yet. Say hello!");
    const user = userEvent.setup();
    const big = new File(["x"], "huge.jpg", { type: "image/jpeg" });
    // Claim the size instead of allocating 3 MB, which slows the whole parallel suite.
    Object.defineProperty(big, "size", { value: 3 * 1024 * 1024 + 1 });
    await user.upload(screen.getByLabelText("Choose a file to attach"), big);
    expect(screen.getByText("Images can be at most 3 MB.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Remove file" }));
    expect(screen.queryByLabelText("Attached file huge.jpg")).not.toBeInTheDocument();
  });

  it("shows the server's refusal and keeps the file", async () => {
    api([], { "POST /api/rooms/10/attachments": { status: 413, body: { detail: "file_too_large" } } });
    renderApp("/rooms/10");
    await screen.findByText("No messages yet. Say hello!");
    const user = userEvent.setup();
    await user.upload(screen.getByLabelText("Choose a file to attach"), new File(["x"], "a.bin"));
    await user.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Files can be at most 20 MB.");
    expect(screen.getByLabelText("Attached file a.bin")).toBeInTheDocument();
  });

  it("shows files with name, size and comment, images inline, and quotes of file-only messages", async () => {
    api([
      msg(1, { text: "", attachment: DOC }),
      msg(2, { text: "a picture", attachment: PIC }),
      msg(3, { text: "about that file", reply_to: { id: 1, author: BOB, text: "", attachment_name: "spec-v3.pdf" } }),
    ]);
    renderApp("/rooms/10");
    const list = await messageList();
    const link = await within(list).findByRole("link", { name: /📎 spec-v3\.pdf/ });
    expect(link).toHaveAttribute("download", "spec-v3.pdf");
    expect(within(list).getByText("(2 KB)")).toBeInTheDocument();
    expect(within(list).getByText("comment: latest requirements")).toBeInTheDocument();
    expect(within(list).getByRole("img", { name: "cat.png" })).toHaveAttribute("src", "/api/attachments/8");
    expect(within(item("about that file")).getByLabelText("Quoted message from bob")).toHaveTextContent("📎 spec-v3.pdf");
  });
});
