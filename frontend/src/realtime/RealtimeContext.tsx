import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { useAuth } from "../auth/AuthContext";
import {
  CLOSE_FORBIDDEN_ORIGIN,
  CLOSE_NOT_AUTHENTICATED,
  parseServerFrame,
  type PresenceStatus,
  type ServerFrame,
} from "./protocol";

/** Tell the server about user activity at most this often per tab (docs/api.md). */
export const ACTIVITY_THROTTLE_MS = 5000;
const RECONNECT_MIN_MS = 1000;
const RECONNECT_MAX_MS = 30000;
// Events that mean "the user interacted with this tab" (requirement 2.2.2).
const ACTIVITY_EVENTS = ["pointerdown", "pointermove", "keydown", "wheel", "touchstart", "focus"] as const;

type RealtimeValue = {
  /** True while this tab's socket is open and has received `ready`. */
  connected: boolean;
  statusOf: (userId: number) => PresenceStatus;
  /** Calls `listener` with every frame this tab receives (including `ready` after each reconnect). */
  subscribe: (listener: FrameListener) => () => void;
};

export type FrameListener = (frame: ServerFrame) => void;

const RealtimeContext = createContext<RealtimeValue | null>(null);

function socketUrl(): string {
  const scheme = window.location.protocol === "https:" ? "wss" : "ws";
  return `${scheme}://${window.location.host}/ws`;
}

/**
 * One WebSocket per tab while signed in: keeps the presence of all users, reports this tab's activity,
 * reconnects with backoff, and signs out locally when the server ends the session (close code 4401).
 */
export function RealtimeProvider({ children }: { children: ReactNode }) {
  const { state, markSignedOut } = useAuth();
  const userId = state.status === "signedIn" ? state.user.id : null;
  const [presence, setPresence] = useState<ReadonlyMap<number, PresenceStatus>>(() => new Map());
  const [connected, setConnected] = useState(false);
  const listeners = useRef(new Set<FrameListener>());

  useEffect(() => {
    if (userId === null) return;
    let socket: WebSocket | null = null;
    let stopped = false;
    let attempts = 0;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    let lastActivitySent = 0;

    function connect() {
      const ws = new WebSocket(socketUrl());
      socket = ws;
      ws.onmessage = (event: MessageEvent) => {
        if (typeof event.data !== "string") return;
        const frame = parseServerFrame(event.data);
        if (frame) for (const listener of listeners.current) listener(frame);
        if (frame?.type === "ready") {
          attempts = 0;
          // Opening the socket already counts as activity on the server.
          lastActivitySent = Date.now();
          setPresence(new Map(frame.presence.map((entry) => [entry.user_id, entry.status])));
          setConnected(true);
        } else if (frame?.type === "presence") {
          setPresence((previous) => {
            const next = new Map(previous);
            if (frame.status === "offline") next.delete(frame.user_id);
            else next.set(frame.user_id, frame.status);
            return next;
          });
        }
      };
      ws.onclose = (event: CloseEvent) => {
        if (socket === ws) socket = null;
        setConnected(false);
        if (stopped) return;
        if (event.code === CLOSE_NOT_AUTHENTICATED) {
          // Signed out, revoked elsewhere, or a password reset: this browser is no longer signed in.
          markSignedOut();
          return;
        }
        if (event.code === CLOSE_FORBIDDEN_ORIGIN) return; // a deployment error; retrying cannot fix it
        const delay = Math.min(RECONNECT_MAX_MS, RECONNECT_MIN_MS * 2 ** attempts);
        attempts += 1;
        retryTimer = setTimeout(connect, delay);
      };
    }

    function onActivity() {
      const now = Date.now();
      if (now - lastActivitySent < ACTIVITY_THROTTLE_MS) return;
      if (socket?.readyState !== WebSocket.OPEN) return;
      lastActivitySent = now;
      socket.send(JSON.stringify({ type: "activity" }));
    }

    function onVisibility() {
      if (document.visibilityState === "visible") onActivity();
    }

    connect();
    for (const name of ACTIVITY_EVENTS) window.addEventListener(name, onActivity, { passive: true });
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      stopped = true;
      clearTimeout(retryTimer);
      for (const name of ACTIVITY_EVENTS) window.removeEventListener(name, onActivity);
      document.removeEventListener("visibilitychange", onVisibility);
      socket?.close(1000);
    };
  }, [userId, markSignedOut]);

  const statusOf = useCallback(
    (id: number): PresenceStatus => (connected ? (presence.get(id) ?? "offline") : "offline"),
    [connected, presence],
  );
  const subscribe = useCallback((listener: FrameListener) => {
    listeners.current.add(listener);
    return () => {
      listeners.current.delete(listener);
    };
  }, []);
  const value = useMemo(() => ({ connected, statusOf, subscribe }), [connected, statusOf, subscribe]);
  return <RealtimeContext.Provider value={value}>{children}</RealtimeContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components -- hook belongs with its provider
export function useRealtime(): RealtimeValue {
  const value = useContext(RealtimeContext);
  if (!value) throw new Error("useRealtime must be used inside RealtimeProvider");
  return value;
}

/** Presence of one user: online, AFK or offline (2.2.1). Offline while this tab is disconnected. */
// eslint-disable-next-line react-refresh/only-export-components -- hook belongs with its provider
export function usePresence(userId: number): PresenceStatus {
  return useRealtime().statusOf(userId);
}
