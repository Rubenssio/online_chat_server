import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { errorMessage } from "../api/client";
import { messagesApi, type ChatTarget, type Message, type Outgoing } from "../api/messages";
import type { ServerFrame } from "../realtime/protocol";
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
    const reply_to = replacement
      ? { id, author: replacement.author, text: replacement.text, attachment_name: replacement.attachment?.filename ?? null }
      : null;
    return { ...m, reply_to };
  });
}

/** Whether a message frame belongs to this chat (dialog frames carry the peer; room frames do not). */
export function frameIsFor(frame: ServerFrame, target: ChatTarget): boolean {
  if (frame.type === "message_created" || frame.type === "message_updated") {
    return target.kind === "room"
      ? frame.peer_id === null && frame.message.room_id === target.roomId
      : frame.peer_id === target.peerId;
  }
  if (frame.type === "message_deleted") {
    return target.kind === "room" ? frame.room_id === target.roomId : frame.peer_id === target.peerId;
  }
  return false;
}

export type ChatMessages = {
  /** The chat, as a stable object (safe in effect dependencies). */
  target: ChatTarget;
  messages: Message[];
  hasMore: boolean;
  loading: boolean;
  loadingOlder: boolean;
  error: string | null;
  loadOlder: () => Promise<void>;
  send: (text: string, replyToId: number | null, outgoing?: Outgoing) => Promise<Message>;
  edit: (id: number, text: string) => Promise<void>;
  remove: (id: number) => Promise<void>;
};

/**
 * History and live messages of one chat, a room or a dialog (2.5.1, 2.5.6, 4.2). Loads the newest page, pages backwards on demand,
 * applies `message_*` frames, and reloads the newest page after every reconnect (`ready`), because frames
 * sent while the socket was down are lost.
 */
export function useChatMessages(chat: ChatTarget): ChatMessages {
  const { subscribe } = useRealtime();
  // A stable object per chat, so callbacks and effects re-run only when the chat changes.
  const kind = chat.kind;
  const chatId = chat.kind === "room" ? chat.roomId : chat.peerId;
  const target = useMemo<ChatTarget>(
    () => (kind === "room" ? { kind, roomId: chatId } : { kind, peerId: chatId }),
    [kind, chatId],
  );
  const [messages, setMessages] = useState<Message[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const olderInFlight = useRef(false);
  const oldestId = useRef<number | null>(null);
  // Bumped by every reload of the newest page; an older page requested before that is stale and dropped.
  const generation = useRef(0);
  // Ids deleted (by frame) while this chat is open. A page requested before a deletion may still contain the
  // message; ids are never reused, so filtering every page by this set keeps it gone.
  const deletedIds = useRef(new Set<number>());

  const loadNewest = useCallback(async () => {
    generation.current += 1;
    try {
      const fetched = await messagesApi.page(target, undefined, PAGE_SIZE);
      const page = { ...fetched, items: fetched.items.filter((m) => !deletedIds.current.has(m.id)) };
      // Again when applying: an older page requested while this reload was in flight is stale too.
      generation.current += 1;
      // From the unfiltered page: if every message on it was deleted, older pages must still load.
      const first = fetched.items[0]?.id ?? null;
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
  }, [target]);

  const loadOlder = useCallback(async () => {
    const before = oldestId.current;
    if (olderInFlight.current || before === null) return;
    olderInFlight.current = true;
    setLoadingOlder(true);
    const started = generation.current;
    try {
      const page = await messagesApi.page(target, before, PAGE_SIZE);
      if (generation.current !== started) return; // the list was reloaded meanwhile; this page would leave a gap
      oldestId.current = page.items[0]?.id ?? before;
      setMessages((current) => mergeMessages(current, page.items.filter((m) => !deletedIds.current.has(m.id))));
      setHasMore(page.has_more);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      olderInFlight.current = false;
      setLoadingOlder(false);
    }
  }, [target]);

  useEffect(() => {
    void loadNewest();
    return subscribe((frame) => {
      if (frame.type === "ready") {
        void loadNewest();
      } else if (!frameIsFor(frame, target)) {
        return;
      } else if (frame.type === "message_created") {
        const message = frame.message;
        setMessages((current) => mergeMessages(current, [message]));
      } else if (frame.type === "message_updated") {
        const message = frame.message;
        setMessages((current) => updateQuotes(replaceLoaded(current, message), message.id, message));
      } else if (frame.type === "message_deleted") {
        const id = frame.message_id;
        deletedIds.current.add(id);
        setMessages((current) => updateQuotes(current.filter((m) => m.id !== id), id, null));
      }
    });
  }, [target, loadNewest, subscribe]);

  const send = useCallback(
    async (text: string, replyToId: number | null, outgoing?: Outgoing) => {
      const message = outgoing
        ? await messagesApi.sendWithFile(target, text, replyToId, outgoing)
        : await messagesApi.send(target, text, replyToId);
      setMessages((current) => mergeMessages(current, [message]));
      return message;
    },
    [target],
  );

  const edit = useCallback(
    async (id: number, text: string) => {
      const message = await messagesApi.edit(target, id, text);
      setMessages((current) => updateQuotes(replaceLoaded(current, message), id, message));
    },
    [target],
  );

  const remove = useCallback(
    async (id: number) => {
      await messagesApi.remove(target, id);
      deletedIds.current.add(id);
      setMessages((current) => updateQuotes(current.filter((m) => m.id !== id), id, null));
    },
    [target],
  );

  return { target, messages, hasMore, loading, loadingOlder, error, loadOlder, send, edit, remove };
}
