import { useCallback, useEffect, useRef, useState } from "react";

import { errorMessage } from "../api/client";
import { messagesApi, type Message } from "../api/messages";
import { useRealtime } from "../realtime/RealtimeContext";

const PAGE_SIZE = 50;

/** Adds or replaces messages by id and keeps the list in id (chronological) order. */
export function mergeMessages(current: Message[], incoming: Message[]): Message[] {
  const byId = new Map(current.map((m) => [m.id, m]));
  for (const m of incoming) byId.set(m.id, m);
  return [...byId.values()].sort((a, b) => a.id - b.id);
}

/** Replaces messages that are loaded; ignores others (an edit of history not scrolled to yet). */
function replaceLoaded(current: Message[], message: Message): Message[] {
  return current.map((m) => (m.id === message.id ? message : m));
}

/** Replies show the original as it is now: refresh or drop their quote when it changes. */
function updateQuotes(messages: Message[], id: number, replacement: Message | null): Message[] {
  return messages.map((m) => {
    if (m.reply_to?.id !== id) return m;
    const reply_to = replacement ? { id, author: replacement.author, text: replacement.text } : null;
    return { ...m, reply_to };
  });
}

export type RoomMessages = {
  messages: Message[];
  hasMore: boolean;
  loading: boolean;
  loadingOlder: boolean;
  error: string | null;
  loadOlder: () => Promise<void>;
  send: (text: string, replyToId: number | null) => Promise<Message>;
  edit: (id: number, text: string) => Promise<void>;
  remove: (id: number) => Promise<void>;
};

/**
 * History and live messages of one room (2.5.6, 4.2). Loads the newest page, pages backwards on demand,
 * applies `message_*` frames, and reloads the newest page after every reconnect (`ready`), because frames
 * sent while the socket was down are lost.
 */
export function useRoomMessages(roomId: number): RoomMessages {
  const { subscribe } = useRealtime();
  const [messages, setMessages] = useState<Message[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const olderInFlight = useRef(false);
  const oldestId = useRef<number | null>(null);
  // Bumped by every reload of the newest page; an older page requested before that is stale and dropped.
  const generation = useRef(0);

  const loadNewest = useCallback(async () => {
    generation.current += 1;
    try {
      const page = await messagesApi.page(roomId, undefined, PAGE_SIZE);
      const first = page.items[0]?.id ?? null;
      // Keep only messages newer than the page (frames that raced the request); older pages are dropped,
      // since they may have missed edits and deletions while the socket was down.
      setMessages((current) => {
        const newest = page.items.at(-1)?.id ?? 0;
        return mergeMessages(
          page.items,
          current.filter((m) => m.id > newest),
        );
      });
      oldestId.current = first;
      setHasMore(page.has_more);
      setError(null);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, [roomId]);

  const loadOlder = useCallback(async () => {
    const before = oldestId.current;
    if (olderInFlight.current || before === null) return;
    olderInFlight.current = true;
    setLoadingOlder(true);
    const started = generation.current;
    try {
      const page = await messagesApi.page(roomId, before, PAGE_SIZE);
      if (generation.current !== started) return; // the list was reloaded meanwhile; this page would leave a gap
      oldestId.current = page.items[0]?.id ?? before;
      setMessages((current) => mergeMessages(current, page.items));
      setHasMore(page.has_more);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      olderInFlight.current = false;
      setLoadingOlder(false);
    }
  }, [roomId]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch; state changes after the request
    void loadNewest();
    return subscribe((frame) => {
      if (frame.type === "ready") {
        void loadNewest();
      } else if (frame.type === "message_created" && frame.message.room_id === roomId) {
        const message = frame.message;
        setMessages((current) => mergeMessages(current, [message]));
      } else if (frame.type === "message_updated" && frame.message.room_id === roomId) {
        const message = frame.message;
        setMessages((current) => updateQuotes(replaceLoaded(current, message), message.id, message));
      } else if (frame.type === "message_deleted" && frame.room_id === roomId) {
        const id = frame.message_id;
        setMessages((current) => updateQuotes(current.filter((m) => m.id !== id), id, null));
      }
    });
  }, [roomId, loadNewest, subscribe]);

  const send = useCallback(
    async (text: string, replyToId: number | null) => {
      const message = await messagesApi.send(roomId, text, replyToId);
      setMessages((current) => mergeMessages(current, [message]));
      return message;
    },
    [roomId],
  );

  const edit = useCallback(
    async (id: number, text: string) => {
      const message = await messagesApi.edit(roomId, id, text);
      setMessages((current) => updateQuotes(replaceLoaded(current, message), id, message));
    },
    [roomId],
  );

  const remove = useCallback(
    async (id: number) => {
      await messagesApi.remove(roomId, id);
      setMessages((current) => updateQuotes(current.filter((m) => m.id !== id), id, null));
    },
    [roomId],
  );

  return { messages, hasMore, loading, loadingOlder, error, loadOlder, send, edit, remove };
}
