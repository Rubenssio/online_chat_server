// M02 UI tests: presence over the WebSocket (2.2.1-2.2.3, 2.7.2) and session end by socket close (2.2.4).
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PresenceIndicator } from "../components/PresenceIndicator";
import { FakeWebSocket } from "../test/fakeWebSocket";
import { ALICE, renderApp, stubApi } from "../test/fakeApi";
import { parseServerFrame } from "./protocol";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
  FakeWebSocket.reset();
});

const SIGNED_IN = { "GET /api/auth/me": { status: 200, body: ALICE } };

/** The socket opens in an effect after the signed-in render; on slow machines that is a moment later. */
async function openedSocket(): Promise<FakeWebSocket> {
  await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(1));
  return FakeWebSocket.latest();
}

async function signedInWithSocket(): Promise<FakeWebSocket> {
  stubApi(SIGNED_IN);
  renderApp("/");
  await screen.findByRole("heading", { name: "Welcome, alice" });
  const socket = await openedSocket();
  act(() => {
    socket.serverOpen();
    socket.serverSend({ type: "ready", user_id: ALICE.id, presence: [{ user_id: ALICE.id, status: "online" }] });
  });
  return socket;
}

function ownStatus(): HTMLElement {
  return screen.getByRole("status", { name: "Your status" });
}

describe("presence in the header (2.2.1)", () => {
  it("opens one socket to /ws on the same origin once signed in", async () => {
    const socket = await signedInWithSocket();
    expect(FakeWebSocket.instances).toHaveLength(1);
    expect(socket.url).toBe(`ws://${window.location.host}/ws`);
  });

  it("shows offline until the socket is ready, then online", async () => {
    stubApi(SIGNED_IN);
    renderApp("/");
    await screen.findByRole("heading", { name: "Welcome, alice" });
    expect(within(ownStatus()).getByText("Offline")).toBeInTheDocument();
    const socket = await openedSocket();
    act(() => {
      socket.serverOpen();
      socket.serverSend({ type: "ready", user_id: 1, presence: [{ user_id: 1, status: "online" }] });
    });
    expect(within(ownStatus()).getByText("Online")).toBeInTheDocument();
  });

  it("follows presence frames: AFK, then online again (2.2.2)", async () => {
    const socket = await signedInWithSocket();
    act(() => socket.serverSend({ type: "presence", user_id: 1, status: "afk" }));
    expect(within(ownStatus()).getByText("AFK")).toBeInTheDocument();
    act(() => socket.serverSend({ type: "presence", user_id: 1, status: "online" }));
    expect(within(ownStatus()).getByText("Online")).toBeInTheDocument();
  });

  it("ignores frames it does not understand", async () => {
    const socket = await signedInWithSocket();
    act(() => socket.serverSend({ type: "presence", user_id: 1, status: "sleepy" }));
    expect(within(ownStatus()).getByText("Online")).toBeInTheDocument();
  });
});

describe("activity reporting (2.2.2, 2.2.3)", () => {
  it("sends activity on interaction, at most once every 5 seconds per tab", async () => {
    let now = 1_000_000;
    vi.spyOn(Date, "now").mockImplementation(() => now);
    const socket = await signedInWithSocket();

    now += 1000; // the socket opening already counted as activity
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "a" }));
    expect(socket.sentFrames()).toEqual([]);

    now += 5000;
    window.dispatchEvent(new PointerEvent("pointerdown"));
    expect(socket.sentFrames()).toEqual([{ type: "activity" }]);

    now += 1000;
    window.dispatchEvent(new WheelEvent("wheel"));
    expect(socket.sentFrames()).toHaveLength(1);

    now += 5000;
    window.dispatchEvent(new FocusEvent("focus"));
    expect(socket.sentFrames()).toEqual([{ type: "activity" }, { type: "activity" }]);
  });
});

describe("connection lifecycle", () => {
  it("a 4401 close signs this browser out locally (session ended elsewhere, 2.2.4)", async () => {
    const socket = await signedInWithSocket();
    act(() => socket.serverClose(4401));
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(FakeWebSocket.instances).toHaveLength(1);
  });

  it("does not reconnect after an origin rejection (4403)", async () => {
    const socket = await signedInWithSocket();
    vi.useFakeTimers();
    act(() => socket.serverClose(4403));
    act(() => vi.advanceTimersByTime(60000));
    expect(FakeWebSocket.instances).toHaveLength(1);
  });

  it("reconnects after an unexpected close, with backoff", async () => {
    const socket = await signedInWithSocket();
    vi.useFakeTimers();
    act(() => socket.serverClose(1006));
    expect(within(ownStatus()).getByText("Offline")).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(999));
    expect(FakeWebSocket.instances).toHaveLength(1);
    act(() => vi.advanceTimersByTime(1));
    expect(FakeWebSocket.instances).toHaveLength(2);
    // Second failure in a row waits twice as long.
    act(() => FakeWebSocket.latest().serverClose(1006));
    act(() => vi.advanceTimersByTime(1999));
    expect(FakeWebSocket.instances).toHaveLength(2);
    act(() => vi.advanceTimersByTime(1));
    expect(FakeWebSocket.instances).toHaveLength(3);
  });
});

describe("PresenceIndicator", () => {
  it.each([
    ["online", "Online"],
    ["afk", "AFK"],
    ["offline", "Offline"],
  ] as const)("%s shows a decorative dot and a text label", (status, label) => {
    render(<PresenceIndicator status={status} />);
    expect(screen.getByText(label)).toBeInTheDocument();
    expect(screen.getByTestId("presence-dot")).toHaveAttribute("aria-hidden", "true");
  });

  it("can keep the label for screen readers only", () => {
    render(<PresenceIndicator status="afk" hideLabel />);
    expect(screen.getByText("AFK")).toBeInTheDocument();
  });
});

describe("parseServerFrame", () => {
  it("accepts the contract frames and rejects anything else", () => {
    expect(parseServerFrame('{"type":"presence","user_id":2,"status":"offline"}')).toEqual({
      type: "presence",
      user_id: 2,
      status: "offline",
    });
    expect(parseServerFrame('{"type":"ready","user_id":1,"presence":[]}')).not.toBeNull();
    expect(parseServerFrame('{"type":"ready","user_id":1,"presence":[{"user_id":2,"status":"offline"}]}')).toBeNull();
    expect(parseServerFrame('{"type":"presence","user_id":"2","status":"online"}')).toBeNull();
    expect(parseServerFrame("not json")).toBeNull();
    expect(parseServerFrame("[1]")).toBeNull();
  });
});
