import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import type { ChatTarget } from "../api/messages";
import { chatKey, unreadApi } from "../api/unread";
import { useAuth } from "../auth/AuthContext";
import type { ServerFrame } from "../realtime/protocol";
import { useRealtime } from "../realtime/RealtimeContext";

type UnreadValue = {
  /** Unread messages in this chat (0 when none or not loaded). */
  countOf: (target: ChatTarget) => number;
  /** Sum over all rooms, for the collapsed rooms list. */
  roomsTotal: number;
  /** Used by `useMarkRead`: which chat this tab shows, so its new messages are not counted. */
  setViewing: (key: string | null) => void;
  setCount: (key: string, count: number) => void;
};

const UnreadContext = createContext<UnreadValue | null>(null);

function isVisible(): boolean {
  return document.visibilityState === "visible";
}

/** The chat a message frame belongs to, as a `chatKey`. */
function frameKey(frame: ServerFrame): string | null {
  if (frame.type === "message_created" || frame.type === "message_updated") {
    if (frame.peer_id !== null) return chatKey({ kind: "dialog", peerId: frame.peer_id });
    return frame.message.room_id === null ? null : chatKey({ kind: "room", roomId: frame.message.room_id });
  }
  if (frame.type === "message_deleted" || frame.type === "unread") {
    if (frame.peer_id !== null) return chatKey({ kind: "dialog", peerId: frame.peer_id });
    return frame.room_id === null ? null : chatKey({ kind: "room", roomId: frame.room_id });
  }
  if (frame.type === "room_removed") return chatKey({ kind: "room", roomId: frame.room_id });
  return null;
}

/**
 * Unread counts per room and dialog (2.7.1, 4.4). The server counts from its read markers, so messages sent
 * while the user was offline show up on the next load (2.5.6). Loaded after every (re)connect; a
 * `message_created` from someone else adds one unless this tab is showing that chat; an `unread` frame (a read
 * in any tab of this user) replaces the count.
 */
export function UnreadProvider({ children }: { children: ReactNode }) {
  const { state } = useAuth();
  const { subscribe } = useRealtime();
  const userId = state.status === "signedIn" ? state.user.id : null;
  const [counts, setCounts] = useState<ReadonlyMap<string, number>>(() => new Map());
  const viewing = useRef<string | null>(null);
  // Read inside the frame listener without re-subscribing on every change.
  const current = useRef(counts);
  useEffect(() => {
    current.current = counts;
  }, [counts]);

  const setCount = useCallback((key: string, count: number) => {
    setCounts((previous) => {
      if ((previous.get(key) ?? 0) === count) return previous;
      const next = new Map(previous);
      if (count > 0) next.set(key, count);
      else next.delete(key);
      return next;
    });
  }, []);

  // Loads can overlap (a reconnect and a deletion, say); an answer older than one already applied is dropped,
  // or it would bring back counts from before the newer load.
  const sent = useRef(0);
  const applied = useRef(0);
  const load = useCallback(async () => {
    const seq = ++sent.current;
    try {
      const body = await unreadApi.counts();
      if (seq < applied.current) return;
      applied.current = seq;
      const next = new Map<string, number>();
      for (const r of body.rooms) next.set(chatKey({ kind: "room", roomId: r.room_id }), r.count);
      for (const d of body.dialogs) next.set(chatKey({ kind: "dialog", peerId: d.peer_id }), d.count);
      // The chat on screen is being marked read; a count fetched meanwhile would bring the badge back.
      if (viewing.current !== null && isVisible()) next.delete(viewing.current);
      setCounts(next);
    } catch {
      // Keep what we had; the next reconnect tries again.
    }
  }, []);

  useEffect(() => {
    if (userId === null) return;
    const unsubscribe = subscribe((frame) => {
      const key = frameKey(frame);
      if (frame.type === "ready") {
        void load();
      } else if (frame.type === "message_created" && key !== null) {
        if (frame.message.author?.id === userId) return;
        if (key === viewing.current && isVisible()) return; // the open chat marks it read
        setCounts((previous) => new Map(previous).set(key, (previous.get(key) ?? 0) + 1));
      } else if (frame.type === "unread" && key !== null) {
        setCount(key, frame.count);
      } else if (frame.type === "room_removed" && key !== null) {
        setCount(key, 0);
      } else if (frame.type === "contacts_changed") {
        // A peer's account may be gone with its dialog (2.1.5); drop counts of dialogs that no longer exist.
        if ([...current.current.keys()].some((k) => k.startsWith("dialog:"))) void load();
      } else if (frame.type === "message_deleted" && key !== null) {
        // Whether the deleted message was unread is known only to the server.
        if ((current.current.get(key) ?? 0) > 0) void load();
      }
    });
    return () => {
      unsubscribe();
      setCounts(new Map());
    };
  }, [userId, subscribe, load, setCount]);

  const countOf = useCallback((target: ChatTarget) => counts.get(chatKey(target)) ?? 0, [counts]);
  const roomsTotal = useMemo(
    () => [...counts].reduce((sum, [key, n]) => (key.startsWith("room:") ? sum + n : sum), 0),
    [counts],
  );
  const setViewing = useCallback((key: string | null) => {
    viewing.current = key;
  }, []);
  const value = useMemo(
    () => ({ countOf, roomsTotal, setViewing, setCount }),
    [countOf, roomsTotal, setViewing, setCount],
  );
  return <UnreadContext.Provider value={value}>{children}</UnreadContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components -- hook belongs with its provider
export function useUnread(): UnreadValue {
  const value = useContext(UnreadContext);
  if (!value) throw new Error("useUnread must be used inside UnreadProvider");
  return value;
}

/**
 * Marks the chat on screen read (2.7.1: cleared when the user opens it): when it opens, whenever a newer
 * message is shown, and when the tab becomes visible again. A hidden tab does not mark anything read.
 */
// eslint-disable-next-line react-refresh/only-export-components -- hook belongs with its provider
export function useMarkRead(target: ChatTarget, newestId: number | null): void {
  const { setViewing, setCount } = useUnread();
  const key = chatKey(target);
  const sent = useRef<{ key: string; id: number }>({ key, id: 0 });

  useEffect(() => {
    setViewing(key);
    return () => setViewing(null);
  }, [key, setViewing]);

  useEffect(() => {
    function mark() {
      if (newestId === null || !isVisible()) return;
      if (sent.current.key === key && newestId <= sent.current.id) return;
      sent.current = { key, id: newestId };
      setCount(key, 0); // at once; the server's answer (and its frame to other tabs) follows
      unreadApi.markRead(target, newestId).then(
        (count) => {
          // A newer read was sent meanwhile; this older answer would bring back a stale count.
          if (sent.current.key === key && sent.current.id === newestId) setCount(key, count);
        },
        () => {
          sent.current = { key, id: 0 }; // try again with the next message or visibility change
        },
      );
    }
    mark();
    document.addEventListener("visibilitychange", mark);
    return () => document.removeEventListener("visibilitychange", mark);
  }, [key, target, newestId, setCount]);
}
